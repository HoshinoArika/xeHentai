"""Evidence for superseded images. No deletion authority comes from a filename."""
from collections import defaultdict
import csv
from pathlib import Path
import re
import stat

from .integrity import inspect_image

SHA256 = re.compile('[a-f0-9]{64}')
HEADERS = ('画廊ID','页码','旧暂存SHA256','旧备份SHA256','正式SHA256')


def names(page):
    return '.partials/%06d.part'%page, '.originals/%06d.source'%page


def read_audit(path, ids):
    """A one-shot, explicitly supplied review. Ignore every path in the CSV."""
    if not ids:
        raise ValueError('历史副本核查必须指定画廊 ID')
    records=defaultdict(dict)
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader=csv.DictReader(stream)
        if any((reader.fieldnames or []).count(field)!=1 for field in HEADERS):
            raise ValueError('历史核查表缺少唯一的页码或哈希列')
        for row in reader:
            gid,page,a,b,new=(row.get(field) or '' for field in HEADERS)
            if (None in row or not re.fullmatch('[0-9]{1,16}',gid)
                    or not re.fullmatch('[1-9][0-9]{0,8}',page) or page in records[gid]
                    or not SHA256.fullmatch(a) or a!=b or a==new or not SHA256.fullmatch(new)):
                raise ValueError('历史核查表第 %d 行无效、重复或两份旧哈希不一致'%reader.line_num)
            records[gid][page]=(a,new)
    if not ids.issubset(records):
        raise ValueError('历史核查表缺少所选画廊')
    return records


def normal_file(path):
    st=path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or
            getattr(st,'st_file_attributes',0)&0x400):
        raise ValueError('非独立常规文件')
    return [st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_dev,st.st_ino]


def capture(folder, data, fid, prior, item, opts):
    """Snapshot identity before swapping the page. Hash old copies only in cleanup."""
    if (not prior or not opts.get('cleanup_temp_after_success')
            or not opts.get('cleanup_superseded_images',True) or opts.get('keep_previous_image')
            or opts.get('original_backup_policy')=='always' or
            prior.get('sha256')==item['sha256'] or not prior.get('original')):
        return None
    old=prior.get('original_sha256') or prior['sha256']
    if not SHA256.fullmatch(old) or old!=prior['sha256'] or old==item['sha256']:
        return None  # a converted source is not an expendable display copy
    part,source=names(fid)
    original=Path(prior['original']).as_posix()
    if original!=source and original!='.originals/%06d-%s.source'%(fid,old[:12]):
        return None
    from .gallery_cleanup import _private
    stamps={}
    for name in (part,original):
        try:stamps[name]=normal_file(_private(folder,name))
        except (OSError,ValueError):continue
    if stamps:
        return dict(kind='upgrade',gid=str(data['gid']),page=str(fid),old=old,
                    final=item['sha256'],files=stamps)


def publish(data, entry):
    """Idempotently transfer evidence before retiring the quality journal."""
    record=entry.get('superseded')
    if not record:return
    prior=entry.get('prior') or {}
    if (record.get('gid')!=str(data['gid']) or record.get('page')!=str(entry['page'])
            or record.get('old')!=prior.get('sha256') or record.get('kind')!='upgrade'
            or record.get('final')!=entry['item']['sha256'] or entry['keep']):
        raise ValueError('升级清理记录与画质事务不匹配')
    pending=data.setdefault('cleanup',{}).setdefault('versions',[])
    if record not in pending:pending.append(record)


def present(path):
    # Unlike exists(), permission and network failures cannot masquerade as absence.
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def require_idle(folder, fid, *, removing=None):
    for prefix, suffix in (('quality-', 'resume'), ('quality-', 'part'), ('quality-', 'final'),
                           ('', 'resume'), ('', 'final')):
        marker = folder / '.partials' / ('%s%06d.%s' % (prefix, fid, suffix))
        if marker != removing and present(marker):
            raise ValueError('出现新的续传或升级文件')


def active(inventory, fid):
    stems=('.partials/%06d.'%fid,'.partials/quality-%06d.'%fid)
    return any(stem+suffix in inventory for stem in stems for suffix in ('resume','final')) or (
        stems[1]+'part' in inventory)


def referenced(data):
    files=set(data.get('known_files',{}).values())
    for item in data['pages'].values():
        files.update(item.get(k) for k in ('file','original'))
    return {str(p).replace('\\','/').casefold() for p in files if p}


def final_signature(folder,item,good,digest):
    name=item.get('file','')
    if (not name or Path(name).name!=name or ':' in name or
            item.get('sha256')!=digest or good.get('sha256')!=digest):
        raise ValueError('正式文件未通过当前版本校验')
    return normal_file(folder/name)


def check_old(folder,name,digest,stamp,session,decode=False):
    from .gallery_cleanup import _private, _cancel
    import hashlib
    _cancel(session)
    path=_private(folder,name)
    before=normal_file(path)
    if stamp is not None and before!=stamp:raise ValueError('旧文件身份已变化')
    with session.runtime.io_lease(session.options,session._cancel):
        if decode:
            info=inspect_image(path)
            actual=info['sha256']
        else:
            info={}
            h=hashlib.sha256()
            with path.open('rb') as stream:
                while block:=stream.read(1024*1024):
                    _cancel(session)
                    h.update(block)
            actual=h.hexdigest()
    if actual!=digest or normal_file(path)!=before:raise ValueError('旧文件哈希或状态变化')
    return before,info


def prepare(folder,data,good,opts,session,inventory,selected,notices):
    """Return reserved paths, independently gated groups and unresolved evidence."""
    from .gallery_cleanup import _cancel
    gid=str(data['gid'])
    audit=opts.get('_review')
    policy=opts['legacy_cleanup_policy']
    refs=referenced(data)
    reserved=set()
    groups=[]
    delayed=[]
    prior=data.get('cleanup',{}).get('versions',[])
    previous={id(record) for record in prior}
    records=list(prior)
    audited={r['page'] for r in prior if r['kind']=='audit'}
    if audit:
        for key,(old,new) in audit.items():
            if key not in audited:
                records.append(dict(kind='audit',gid=gid,page=key,old=old,final=new,
                                    files=dict.fromkeys(names(int(key)))))
    counts=defaultdict(int)
    for record in records:counts[record['page']]+=1
    for index,record in enumerate(records):
        session._filesystem_progress.update('核对旧版归属',index,len(records))
        _cancel(session)
        key=record['page']
        fid=int(key)
        legacy=record['kind']=='audit'
        part,source=names(fid)
        old,new=record['old'],record['final']
        allowed={part,source}
        if not legacy:allowed.add('.originals/%06d-%s.source'%(fid,old[:12]))
        files=record['files']
        if (record['kind'] not in ('audit','upgrade') or gid!=record['gid'] or old==new
                or not SHA256.fullmatch(old) or not SHA256.fullmatch(new) or not files
                or not set(files)<=allowed or not 1<=fid<=data['total']):
            raise ValueError('升级清理证据与当前画廊不符')
        existing=[name for name in files if name in inventory]
        resuming=id(record) in previous
        if resuming:
            for name in files.keys()-set(existing):
                notices.add(name,'missing','恢复时已不存在，未计入删除',key)
        if not existing:continue
        conflict=counts[key]>1 or bool(reserved.intersection(existing))
        reserved.update(existing)
        def hold(reason,category='unconfirmed'):
            for name in existing:notices.add(name,category,reason,key)
            if resuming:delayed.append(record)
        if conflict or any(name.casefold() in refs for name in files):
            hold('仍有引用或清理记录冲突');continue
        if (not opts['cleanup_superseded_images'] or opts['keep_previous_image']
                or opts['original_backup_policy']=='always'):
            hold('配置要求保留旧版','policy');continue
        if (legacy and (not audit or audit.get(key)!=(old,new) or policy=='report')
                or (not legacy and audit is not None)):
            hold('需要明确的历史核查授权' if legacy else '本次仅核对历史清单','policy');continue
        if not opts['cleanup_temp_after_success']:
            hold('自动清理已关闭','policy');continue
        if key not in good or not selected(key) or active(inventory,fid):
            hold('不在校验范围或存在活动断点');continue
        item=data['pages'][key]
        if legacy:
            quality=item.get('source_quality',{})
            if (quality.get('s')!='o' or quality.get('e') not in ('endpoint','hash')
                    or item.get('original')!=item['file'] or item.get('original_sha256')!=new):
                hold('当前原图证据不足');continue
            if (len(existing)!=len(files) and not resuming and not
                    (existing==[source] and item.get('retained_source_sha256')==old)):
                if existing==[source] and policy=='duplicates':
                    hold('按策略保留一份历史来源','policy')
                else:hold('缺少成对旧文件或有效恢复记录')
                continue
        try:
            final=final_signature(folder,item,good[key],new)
            cached=session.cache.get(session._key(folder/item['file']))
            if not cached or list(cached[0])!=final or cached[1].get('sha256')!=new:
                raise ValueError('正式文件在校验后变化')
            stamps={}
            for name in sorted(existing,key=lambda p:p!=part):
                stamp,info=check_old(folder,name,old,files[name],session,legacy)
                if legacy and (info['format']!='WEBP' or info['frames']!=1 or
                               stamp[1]>final[1] or
                               not all(a<b for a,b in zip(info['size'],good[key]['size']))):
                    raise ValueError('旧版不符合已核查的缩放版条件')
                stamps[name]=stamp
        except InterruptedError:raise
        except (OSError,ValueError,KeyError,TypeError) as exc:
            hold('旧副本或正式文件复核未通过（%s）'%type(exc).__name__);continue
        candidates=list(stamps)
        if legacy and policy=='duplicates':
            if source not in stamps:
                hold('缺少保留副本');continue
            notices.add(source,'policy','按策略保留一份历史来源',key)
            candidates=[name for name in candidates if name==part]
        if candidates or resuming:
            groups.append((dict(record,files=stamps),candidates,final))
    return reserved,groups,delayed


def execute(folder, data, session, groups, delayed, notices):
    """The durable plan survives a crash. Absence is never counted as a removal."""
    from .gallery_cleanup import _cancel, _private
    total=sum(len(names) for _,names,_ in groups)
    done=0
    for record,candidates,final in groups:
        key=record['page']
        item=data['pages'][key]
        paths=record['files']
        for number,name in enumerate(candidates):
            _cancel(session)
            session._filesystem_progress.update('已核对旧副本处置结果',done,total)
            try:
                if normal_file(folder/item['file'])!=final:
                    raise ValueError('正式文件已变化')
                if not final[-1] and inspect_image(folder/item['file'])['sha256']!=record['final']:
                    raise ValueError('正式文件内容已变化')
                require_idle(folder,int(key))
                # Check the retained partner before removing a duplicate.
                if name.startswith('.partials/'):
                    for partner,stamp in paths.items():
                        if partner!=name and normal_file(_private(folder,partner))!=stamp:
                            raise ValueError('另一份旧副本已变化')
                path=_private(folder,name)
                if normal_file(path)!=paths[name]:
                    raise ValueError('旧副本在核验之后变化')
                if not paths[name][-1]:
                    check_old(folder,name,record['old'],paths[name],session)
                _cancel(session)
                path.unlink()
            except InterruptedError:raise
            except (ValueError,OSError) as exc:
                delayed.append(record)
                state='failed' if isinstance(exc,OSError) else 'unconfirmed'
                notices.add(name,state,'删除未确认（%s）'%type(exc).__name__,key)
                for rest in candidates[number+1:]:
                    notices.add(rest,'unconfirmed','同页前序操作未完成',key)
                break
            notices.add(name,'removed','旧版副本已删除',key,paths[name][0])
            done+=1
        else:
            if record['kind']=='audit':
                _,source=names(int(key))
                if source in paths and source not in candidates:
                    item['retained_source_sha256']=record['old']
                else:
                    item.pop('retained_source_sha256',None)
    return delayed
