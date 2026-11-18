"""Read-only, best-effort GPU process attribution. Never infer an account from a GPU alone."""
import csv
import io
import math
import pathlib
import re
import subprocess
import time


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (ValueError, TypeError):
        return None


def identity(pid, proc=pathlib.Path('/proc')):
    """Read no argv/environment. Guard PID reuse and translate user-namespace UIDs."""
    try:
        root = proc / str(int(pid))
        start = root.joinpath('stat').read_text().rsplit(')', 1)[1].split()[19]
        fields = next(line.split()[1:] for line in root.joinpath('status').read_text().splitlines() if line.startswith('Uid:'))
        if len(set(fields)) != 1:
            return None
        host_uid = int(fields[0])
        uid = None
        for line in root.joinpath('uid_map').read_text().splitlines():
            inside, outside, length = map(int, line.split())
            if outside <= host_uid < outside + length:
                uid = inside + host_uid - outside
                break
        groups = root.joinpath('cgroup').read_text()
        containers = set(re.findall(r'(?:/docker/|/docker-)([a-f0-9]{64})(?:[.]scope|/|$)', groups, re.M))
        if uid is None or len(containers) != 1:
            return None
        # Re-read the start time to reject a PID replaced during these reads.
        if root.joinpath('stat').read_text().rsplit(')', 1)[1].split()[19] != start:
            return None
        return (next(iter(containers)), uid, start)
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def parse_compute(raw, uuid_index):
    rows = {}
    for fields in csv.reader(io.StringIO(raw)):
        if not fields:
            continue
        if len(fields) != 4 or fields[0].strip() not in uuid_index:
            raise ValueError('Invalid GPU process inventory')
        uuid, pid, memory, name = (v.strip() for v in fields)
        key = (uuid_index[uuid], int(pid))
        if key[1] <= 0 or key in rows:
            raise ValueError('Ambiguous GPU process inventory')
        rows[key] = {'memory_mib': number(memory), 'mps': 'nvidia-cuda-mps' in pathlib.Path(name).name}
    if len(rows) > 4096:
        raise ValueError('GPU process inventory exceeds collection budget')
    return rows


def parse_pmon(raw):
    header = None
    rows, observed = {}, set()
    for line in raw.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == '#':
            if len(fields) > 2 and fields[1:3] == ['gpu', 'pid']:
                header = fields[1:]
            continue
        if not header or len(fields) < len(header):
            raise ValueError('Unknown pmon format')
        item = dict(zip(header, fields))
        gpu = int(item['gpu'])
        observed.add(gpu)
        if item['pid'] == '-':
            continue
        key = (gpu, int(item['pid']))
        if key[1] <= 0 or key in rows:
            raise ValueError('Ambiguous pmon sample')
        sm = number(item.get('sm'))
        rows[key] = {'memory_mib': number(item.get('fb')), 'sm_percent': sm if sm is not None and sm <= 100 else None,
                     'mps': 'nvidia-cuda-mps' in item.get('command', '')}
    if header is None or not observed or len(rows) > 4096:
        raise ValueError('Missing pmon sample')
    return rows, observed


def collect(config, objects, run, identify=identity):
    result = {'ts': int(time.time()), 'status': 'unavailable', 'accounts': [], 'unassigned': []}
    account_devices = {}
    owners = {}
    labs_by_gpu = {}
    running = {o['Name'].lstrip('/'): o for o in objects if o['State']['Running']}
    for lab, spec in config['labs'].items():
        indices = [int(i) for i in spec.get('indices', [spec.get('index')]) if i is not None]
        for gpu in indices:
            labs_by_gpu.setdefault(gpu, set()).add(lab)
        for user in spec['users']:
            account_devices[(lab, user['name'])] = list(indices)
            obj = running.get(user.get('container', spec.get('prefix', '') + user['name']))
            uid = user.get('uid')
            if obj and isinstance(uid, int) and uid > 0:
                owners.setdefault((obj['Id'], uid), []).append((lab, user['name']))
    def unavailable():
        result['accounts'] = [{'lab': lab, 'user': user, 'devices': [dict(index=gpu, status='unavailable',
            memory_mib=None, sm_max_percent=None, process_count=None) for gpu in indices]} for (lab, user), indices in account_devices.items()]
        return result
    try:
        gpu_raw = run('nvidia-smi', '--query-gpu=index,uuid,mig.mode.current', '--format=csv,noheader,nounits', timeout=10)
        uuid_index, mig = {}, set()
        for fields in csv.reader(io.StringIO(gpu_raw)):
            if len(fields) != 3:
                raise ValueError('Invalid GPU inventory')
            index, uuid, mode = (v.strip() for v in fields)
            uuid_index[uuid] = int(index)
            if mode.lower() == 'enabled': mig.add(int(index))
        if not uuid_index: return unavailable()
        def compute():
            return parse_compute(run('nvidia-smi', '--query-compute-apps=gpu_uuid,pid,used_gpu_memory,process_name',
                                     '--format=csv,noheader,nounits', timeout=10), uuid_index)
        before = compute()
        identities = {pid: identify(pid) for _, pid in before}
        try:
            pmon, observed = parse_pmon(run('nvidia-smi', 'pmon', '-i', ','.join(map(str, sorted(uuid_index.values()))), '-s', 'um', '-c', '1', timeout=12))
        except (OSError, ValueError, subprocess.SubprocessError):
            pmon, observed = {}, set()
        after = compute()
        final_identities = {pid: identify(pid) for _, pid in set(before) | set(after) | set(pmon)}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return unavailable()
    mps_gpus = {gpu for source in (before, after, pmon) for (gpu, pid), item in source.items() if item.get('mps')}
    attributed = {}
    for gpu, pid in sorted(set(before) | set(after) | set(pmon)):
        key = (gpu, pid)
        measurement = after.get(key, pmon.get(key, before.get(key, {})))
        memory = measurement.get('memory_mib')
        sm = pmon.get(key, {}).get('sm_percent') if gpu not in mig else None
        ident = identities.get(pid)
        candidates = owners.get(ident[:2], []) if ident else []
        reason = None
        if gpu in mps_gpus: reason = 'mps'
        elif key not in before or key not in after or not ident or ident != final_identities.get(pid): reason = 'identity_unverified'
        elif len(candidates) != 1: reason = 'account_unverified'
        if reason:
            result['unassigned'].append(dict(index=gpu, pid=pid, memory_mib=memory, sm_percent=sm,
                reason=reason, labs=sorted(labs_by_gpu.get(gpu, set()) | {a[0] for a in candidates})))
            continue
        account = candidates[0]
        if gpu not in account_devices[account]: account_devices[account].append(gpu)
        attributed.setdefault((account, gpu), []).append(dict(pid=pid, memory_mib=memory, sm_percent=sm))
    for account, indices in account_devices.items():
        devices = []
        for gpu in sorted(set(indices)):
            rows = attributed.get((account, gpu), [])
            ambiguous = any(r['index'] == gpu and account[0] in r['labs'] for r in result['unassigned'])
            mem_known = all(r['memory_mib'] is not None for r in rows)
            sm_known = gpu in observed and gpu not in mig and all(r['sm_percent'] is not None for r in rows)
            memory = sum(r['memory_mib'] for r in rows) if mem_known else None
            sm = max((r['sm_percent'] for r in rows), default=0) if sm_known else None
            if not rows and ambiguous: memory = sm = None
            status = 'unattributed' if ambiguous and not rows else 'partial' if ambiguous or not mem_known or not sm_known else 'ok'
            if not rows and gpu not in observed and not ambiguous: status = 'unavailable'; memory = sm = None
            devices.append(dict(index=gpu, status=status, memory_mib=memory, sm_max_percent=sm,
                process_count=len(rows), processes=rows))
        result['accounts'].append(dict(lab=account[0], user=account[1], devices=devices))
    result['status'] = 'partial' if result['unassigned'] or any(d['status'] != 'ok' for a in result['accounts'] for d in a['devices']) else 'ok'
    return result
