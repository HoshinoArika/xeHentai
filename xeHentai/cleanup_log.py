"""Count file outcomes, not warning lines. Keep paths in the per-run report."""
from collections import Counter,defaultdict
import re

LABELS={'policy':'按策略保留','unconfirmed':'未删除','failed':'删除失败或结果待核',
        'missing':'已不存在','deferred':'等待恢复'}


class Notices:
    def __init__(self,inventory):
        self.inventory=inventory
        self.rows={}

    def add(self,name,state,reason,page=None,size=None):
        name=str(name).replace('\\','/')
        if name in self.rows:return
        if size is None and name in self.inventory:
            try:size=self.inventory[name].stat(follow_symlinks=False).st_size
            except OSError:pass
        if not page:
            match=re.fullmatch(r'\.(?:partials|originals)/(\d{6,})(?:-[a-f0-9]{12})?\.(?:source|part)',name)
            if match:page=str(int(match[1]))
        self.rows[name]=dict(path=name,state=state,reason=reason,page=page,bytes=size)

    def finish(self,result,opts,warnings):
        rows=list(self.rows.values())
        counts=Counter(row['state'] for row in rows)
        retained=[r for r in rows if r['state'] in ('policy','unconfirmed')]
        result.update(details=rows,counts=dict(counts),examples=opts['cleanup_log_examples'],
                      retained_files=len(retained),retained_bytes=sum(r['bytes'] or 0 for r in retained),
                      retained_pages=len({r['page'] for r in retained if r['page']}),
                      failed_files=counts['failed'],other_warnings=list(warnings))
        warnings.extend(r['reason']+'，'+LABELS[r['state']]+'：'+r['path'] for r in rows
                        if r['state'] in ('unconfirmed','failed'))
        if warnings and result['status']=='completed':result['status']='warning'
        return result


def log_groups(result,log):
    grouped=defaultdict(list)
    for entry in result.get('details',[]):
        if entry['state'] in LABELS:
            grouped[entry['state'],entry['reason']].append(entry['path'])
    limit=result.get('examples',3)
    for (state,reason),paths in grouped.items():
        emit=log.warning
        if state in ('policy','missing'):emit=log.info
        elif state=='failed':emit=getattr(log,'error',log.warning)
        sample='、'.join(paths[:limit])
        emit('[%s] %s · %d 项%s%s',LABELS[state],reason,len(paths),
             ' · 示例 '+sample if sample else '', ' … 详见清理明细' if len(paths)>limit else '')
    # Older records lack per-file actions. Do not infer success from a warning.
    extra=result.get('other_warnings',[]) if grouped else result.get('warnings',[])
    for warning in extra[:limit]:log.warning('[清理警告] %s',warning)
    if len(extra)>limit:log.warning('[清理警告] 另有 %d 条，详见本轮报告',len(extra)-limit)
    if result.get('error'):getattr(log,'error',log.warning)('[清理未完成] %s',result['error'])


def activity(log,kind,fmt,*args):
    if hasattr(log,'activity'):log.activity(kind,fmt,*args)
    else:log.info(fmt,*args)


def size_text(n):
    if n<1024:return '%d B'%n
    if n<1048576:return '%.2f KiB'%(n/1024)
    return '%.2f MiB'%(n/1048576)


def log_result(result,log):
    if result.get('status')=='deferred' or result.get('reason'):
        log.warning('[等待恢复] 本次未执行删除 · %s',result.get('reason','需先完成其他事务'))
        return
    if result.get('status')=='preview':
        activity(log,'清理预览','[清理预览] 预计可删除 %d 个文件，合计 %s。本次未执行删除。',
                 result['files'],size_text(result['bytes']))
    elif result.get('removed_files'):
        activity(log,'已删除','[已删除] 已确认暂存文件或重复副本 %d 个，文件合计 %s',
                 result['removed_files'],size_text(result['freed_bytes']))
    if result.get('retained_files'):
        log.info('[已保留，未删除] %d 个文件 · 已知大小 %s · 已识别 %d 页',
                 result['retained_files'],size_text(result['retained_bytes']),result['retained_pages'])
    log_groups(result,log)
    if result.get('pending') or result.get('versions'):
        log.warning('[等待恢复] 清理记录已保存，恢复前将重新核对文件')
    if result.get('status')=='warning':
        log.warning('[清理结果] 清理警告不会触发已验证图片重新下载。')


def totals(log,rows):
    summaries=[r['cleanup'] for r in rows if r.get('cleanup')]
    if not summaries:return
    if all(r.get('status')=='preview' for r in summaries):
        activity(log,'清理预览','[清理预览汇总] 预计可删除 %d 个（%s）· 本次删除 0 个',
                 sum(r['files'] for r in summaries),size_text(sum(r['bytes'] for r in summaries)))
        return
    def total(key):return sum(r.get(key,0) for r in summaries)
    log.info('[画廊清理汇总] 已删除 %d 个（%s）· 已保留 %d 个（已知 %s）· 删除失败或待核 %d 个 · 待恢复 %d 个画廊',
             total('removed_files'),size_text(total('freed_bytes')),total('retained_files'),
             size_text(total('retained_bytes')),total('failed_files'),
             sum(bool(r.get('pending') or r.get('versions') or r.get('status')=='deferred') for r in summaries))
    if any('details' not in r and (r.get('warnings') or r.get('error')) for r in summaries):
        log.warning('[清理汇总] 未记录逐项结果的警告不计入文件数量，请查看报告。')
