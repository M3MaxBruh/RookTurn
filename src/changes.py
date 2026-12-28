import os


def take(folder, skip, most=20000):
    root = os.path.abspath(os.fspath(folder))
    try:
        if os.path.islink(root):
            return None
    except OSError:
        return None
    if not os.path.isdir(root):
        return None
    skip_abs = set()
    for item in skip or []:
        text = os.fspath(item)
        if os.path.isabs(text):
            skip_abs.add(os.path.abspath(text))
        else:
            skip_abs.add(os.path.abspath(os.path.join(root, text)))
    result = {}
    count = 0
    stack = [(root, "")]
    while stack:
        dir_abs, rel_prefix = stack.pop()
        try:
            with os.scandir(dir_abs) as iterator:
                for entry in iterator:
                    try:
                        if entry.is_symlink():
                            continue
                        name = entry.name
                        if name == ".git" or name == ".DS_Store":
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if name in ("node_modules", ".venv", "venv", "__pycache__"):
                                continue
                            child_abs = os.path.abspath(os.path.join(dir_abs, name))
                            if child_abs in skip_abs:
                                continue
                            child_rel = name if not rel_prefix else rel_prefix + "/" + name
                            stack.append((child_abs, child_rel))
                        elif entry.is_file(follow_symlinks=False):
                            stat = entry.stat(follow_symlinks=False)
                            count += 1
                            if count > most:
                                return None
                            rel = name if not rel_prefix else rel_prefix + "/" + name
                            result[rel] = [stat.st_size, stat.st_mtime_ns]
                    except OSError:
                        return None
        except OSError:
            return None
    return result


def compare(before, after):
    if before is None or after is None:
        return None
    added = sorted(key for key in after if key not in before)
    removed = sorted(key for key in before if key not in after)
    changed = sorted(
        key for key in before if key in after and before[key] != after[key]
    )
    return (added, changed, removed)
