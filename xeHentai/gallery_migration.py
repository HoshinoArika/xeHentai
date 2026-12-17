"""Atomic same-gallery folder migration after recovery and full local verification."""
import os
from pathlib import Path
from .integrity import MANIFEST,atomic_json
from .naming import gallery_path,invalidate_index,retry_paths,smb_limit
from .filesystem_progress import stage

def maybe_relocate(task,data,good,session):
    source=Path(task.get_fpath());options=task.config
    rule=options.get('gallery_name','{title}')
    if not options.get('name_truncate') or '{title_enriched}' not in rule or '{compact_meta}' not in rule:return source
    if session.options['level']!='full' or len(good)!=data['total']:return source
    if (source/'.xeh-name-migration.json').exists():return source
    # A creation limit must not force a migration of an accessible long directory.
    cap = smb_limit(options['dir'],options)
    if cap is not None and len(source.name.encode()) > cap:
        return source
    if getattr(task,'_naming_decision',{}).get('fallback'):
        return source
    meta = dict(task.meta,gid=task.gid)
    target,decision=gallery_path(options['dir'],meta,options)
    if target==source:return source
    from .gallery_roots import check_target
    check_target(target, options)
    # Reconstruct candidates from metadata instead of persisting path history.
    if any(path==source for path,_ in retry_paths(options['dir'],meta,options,target)):
        return source
    root=Path(options['dir']).resolve()
    if not source.resolve().is_relative_to(root) or source.resolve()==root or not target.resolve().is_relative_to(root):raise ValueError('gallery rename escaped root')
    if os.path.lexists(target):
        task.logger.warning('画廊目录目标已存在，保留当前目录，不覆盖：%s',target);return source
    # A complete self-contained mapping is durable on either side of the atomic rename.
    data['pages']=good;data['complete']=True
    atomic_json(source/MANIFEST,data);session.flush_cache()
    with stage(session,task.logger,'画廊目录迁移',1) as progress:
        progress.update('原子迁移',0,1)
        target.parent.mkdir(parents=True,exist_ok=True)
        if os.path.lexists(target):raise FileExistsError('gallery target appeared; refusing overwrite')
        try:os.rename(source,target)
        except InterruptedError:raise
        except OSError as exc:
            task.logger.warning('画廊目录迁移未完成，继续复用原目录：%s',exc);return source
        task._verified_path=str(target)
        session.relocate_folder(source,target)
        decision.update(actual_path=str(target),reused=True,policy='title-first-v1')
        data['naming']=decision;task._naming_decision=decision
        atomic_json(target/MANIFEST,data)
        invalidate_index(root)
        if getattr(task,'_gallery_index',None):task._gallery_index.note(target)
        if getattr(task,'_background_manager',None):task._background_manager.reserve_folder(target,task)
        progress.update('完成',1,1)
        task.logger.info('画廊目录迁移完成：%s -> %s',source.name,target.name)
    return target
