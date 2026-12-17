"""Retire only known historical application artifacts into the current bounded run."""
import json
from pathlib import Path
import shutil
from .integrity import atomic_json

REPORTS=('check_report.json','check_report.html','check_timing.json','failed_urls.txt')
PROGRAM=('download_script.log','current_run.log','eh.log','background_precheck.log','batch_result.json','failed_urls.txt','debug.htm')

def collect(root,options,program=False):
    target=options.get('run_directory')
    if not target:return []
    root=Path(root).resolve();target=Path(target)/'legacy'/('program' if program else 'download-root')
    names=PROGRAM if program else REPORTS+('.xeh-check-cache.json',)
    moved=[]
    for name in names:
        source=root/name
        if not source.is_file() or source.is_symlink():continue
        if source.resolve() in [Path(options[key]).resolve() for key in ('log_path','log_mirror','background_precheck_log') if options.get(key)]:continue
        if source.resolve().is_relative_to(Path(options['run_directory']).resolve()):continue
        if name=='.xeh-check-cache.json':
            try:
                data=json.loads(source.read_text(encoding='utf-8'))
                if data.get('version')!=2 or not isinstance(data.get('files'),dict):continue
                cp=data.get('interrupted') or {}
                # Completed full checks need no cache. Interrupted entries follow their gallery.
                if cp:
                    from .naming import manifest_paths
                    for manifest in manifest_paths(root, options):
                        folder=manifest.parent.resolve()
                        def inside(key):
                            try:return Path(json.loads(key)[0]).is_relative_to(folder)
                            except (ValueError,TypeError,IndexError):return False
                        keys=[key for key in cp.get('files',[]) if inside(key)]
                        if not keys:continue
                        path=folder/'.xeh-check-cache.json'
                        if path.exists():continue # A newer gallery-local checkpoint wins.
                        atomic_json(path,dict(version=2,files={k:v for k,v in data['files'].items() if inside(k)},interrupted=dict(cp,files=keys)))
            except (OSError,ValueError,TypeError,AttributeError):continue
        target.mkdir(parents=True,exist_ok=True)
        destination=target/name
        if destination.exists():continue
        shutil.move(str(source),destination);moved.append(name)
    return moved
