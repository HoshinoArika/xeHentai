"""Journal a verified original-format receive before its atomic no-copy commit."""
import json
from pathlib import Path
from .integrity import MANIFEST,atomic_json,local_path
JOURNAL=".xeh-original-commit.json"

def recover(folder,data,session):
    marker=folder/JOURNAL
    if marker.is_symlink():raise ValueError('linked original commit journal')
    try:
        journal=json.loads(marker.read_text(encoding='utf-8'))
        if journal.get('version')!=1 or str(journal.get('gid'))!=str(data['gid']):raise ValueError('invalid original commit journal')
        pending=journal['entries']
    except FileNotFoundError:pending=data.get('pending_original_commits',{})
    if not pending:return
    jobs=[];paths={}
    for key,entry in pending.items():
        if not str(key).isdigit() or not 1<=int(key)<=data['total']:raise ValueError('invalid original commit page')
        if entry['source']!='.partials/%06d.part'%int(key) or Path(entry['target']).name!=entry['target'] or not entry['target']:
            raise ValueError('unsafe original commit path')
        if (folder/'.partials').is_symlink() or (hasattr(folder/'.partials','is_junction') and (folder/'.partials').is_junction()):raise ValueError('linked original commit source directory')
        if (folder/entry['source']).is_symlink() or (folder/entry['target']).is_symlink():raise ValueError('linked original commit file')
        if any(v['file']==entry['target'] for k,v in data['pages'].items() if k!=key):raise ValueError('original commit target owned by another page')
        source=local_path(folder,entry['source']);target=local_path(folder,entry['target'])
        if source.exists()==target.exists():raise ValueError('ambiguous original commit; refusing image download')
        current=source if source.exists() else target;paths[key]=(source,target,current)
        jobs.append((current,entry['info']))
    session.check_many(jobs)
    for key,entry in list(pending.items()):
        if session._cancel.is_set():raise InterruptedError('original commit cancelled')
        source,target,current=paths[key];info=session.result(current)
        if info['sha256']!=entry['info']['sha256']:raise ValueError('original commit hash mismatch')
        if current==source:
            # Reuse the migration boundary's fresh type/state/identity protections.
            from .image_names import _move
            _move(source,target,info,session);info=session.result(target)
        item=dict(info,file=target.name,source_name=entry['source_name'],source_name_origin='remote',
            original=target.name,original_sha256=info['sha256'],original_info=info,original_retention='same-as-final',
            conversion=dict(target='original',quality=entry['quality']),download_ori=entry['download_ori'])
        data['pages'][key]=item;data.setdefault('known_files',{})[key]=target.name
        data.pop('pending_original_commits',None);atomic_json(folder/MANIFEST,data)
        marker.unlink(missing_ok=True)

def receive(task,source,fid,source_name,info):
    folder=Path(task.get_fpath());data=task._verification;options=task.config
    if options.get('image_format','original')!='original' or not options.get('cleanup_temp_after_success') or options.get('original_backup_policy','converted-only')=='always':return None
    if Path(source).parent!=folder/'.partials':return None
    suffix={'JPEG':'.jpg','PNG':'.png','WEBP':'.webp','GIF':'.gif','TIFF':'.tiff','BMP':'.bmp','AVIF':'.avif'}.get(info['format'])
    if suffix is None:return None
    from .image_names import render
    name=render(folder,task.gid,fid,task.meta['total'],source_name,suffix,options)
    if (folder/name).exists() or any(item['file']==name for key,item in data['pages'].items() if key!=str(fid)):return None
    if (folder/JOURNAL).exists():raise ValueError('original commit transaction must be recovered first')
    entry=dict(source='.partials/%06d.part'%fid,target=name,info=info,source_name=source_name,
        quality=options.get('image_quality',95),download_ori=bool(options.get('download_ori')))
    atomic_json(folder/JOURNAL,dict(version=1,gid=str(task.gid),entries={str(fid):entry}))
    recover(folder,data,__import__('xeHentai.verification',fromlist=['get_session']).get_session(task))
    return data['pages'][str(fid)]
