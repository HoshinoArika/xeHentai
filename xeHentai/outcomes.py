"""Final problem summaries use structured outcomes, never text-search old logs."""
import json
from pathlib import Path
from .const import TASK_STATE_FINISHED,TASK_STATE_FAILED

def task_rows(engine,options,interrupted=False):
    from .run_history import report_root
    try:
        if not options.get('dir'):raise ValueError('no report root supplied')
        reports=json.loads((report_root(options['dir'],options)/'check_report.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):reports=[]
    if not isinstance(reports,list) or not options.get('verify_images',True):reports=[]
    by_id={str(row.get('gid')):row for row in reports if isinstance(row,dict)}
    rows=[]
    for task in engine._all_tasks.values():
        verification=getattr(task,'_verification',{})
        row=dict(by_id.get(str(getattr(task,'gid','')),{}))
        row.update(gid=str(getattr(task,'gid','')),url=task.url,input_url=getattr(task,'input_url',None) or task.url,title=getattr(task,'_display_title',getattr(task,'meta',{}).get('title','')))
        if getattr(task, 'skipped', False):
            rows.append(dict(gid=row['gid'],url=task.url,input_url=row['input_url'],
                             status='skipped',reason='pending_delete'))
            continue
        if task.state!=TASK_STATE_FINISHED:
            row['status']='failed' if task.state==TASK_STATE_FAILED or not interrupted else ('interrupted' if getattr(task,'meta',{}) else 'not-started')
            row['error']=getattr(task,'_last_error','用户取消，重新运行原脚本可恢复' if interrupted else '任务未完成；请查看本轮任务日志')
            row['images_complete']=bool(getattr(task,'_current_images_complete',False))
        elif row.get('status') not in ('partial','warning'):row['status']='passed'
        cleanup=verification.get('cleanup',row.get('cleanup',{}));naming=verification.get('image_naming',{})
        if task.state==TASK_STATE_FINISHED and (cleanup.get('status') in ('warning','deferred') or naming.get('unmapped')):
            issue=('有文件页序未确定' if naming.get('unmapped') else
                   '清理操作未完成' if cleanup.get('error') or cleanup.get('failed_files') else
                   '有旧文件保留，未删除' if cleanup.get('retained_files') else '清理需复核')
            row.update(status='warning',error=row.get('error') or '图片已验证，'+issue,cleanup=cleanup)
        if getattr(task,'_pending_status',None):
            row.update(status=task._pending_status,error=task._last_error)
        from .unavailable import add_to_row
        add_to_row(task, row)
        rows.append(row)
    return rows

def print_summary(log,rows):
    from .cleanup_log import log_groups,totals as cleanup_totals
    cleanup_totals(log,rows)
    offline = [row['local_gallery'] for row in rows if row.get('local_gallery')]
    if offline:
        log.info('线上失效 %d 本，按清单本地通过 %d 本，缺失或损坏 %d 本，未确认或关闭 %d 本。线上仍计为失败。',
                 len(offline), sum(x['status']=='verified' for x in offline),
                 sum(x['status']=='partial' for x in offline),
                 sum(x['status'] in ('unresolved','off') for x in offline))
    quality=[r['quality'] for r in rows if r.get('quality')]
    if quality:
        log.info('本轮画质：共 %d 页，确认原图 %d，升级 %d，回退 %d，待处理 %d',
                 sum(q['total'] for q in quality), sum(q['states'].get('original',0) for q in quality),
                 sum(q['counts'].get('upgraded',0) for q in quality),sum(q['counts'].get('fallback',0) for q in quality),
                 sum(len(q['issues']) for q in quality))
        log.info('版本明细：缩放 %d，同尺寸转码 %d，已满足偏好 %d，复用画质信息 %d，延后 %d',
                 sum(q['states'].get('resampled',0) for q in quality),
                 sum(q['states'].get('reencoded',0) for q in quality),
                 sum(q['counts'].get('accepted',0) for q in quality),
                 sum(q.get('metadata_reused',0) for q in quality),
                 sum(q['counts'].get('deferred',0) for q in quality))
    if rows:
        from collections import Counter
        totals=Counter(r.get('status') for r in rows)
        log.info('本轮共 %d 个画廊 · 通过 %d · 部分范围 %d · 警告 %d · 失败 %d · 暂停或未完成 %d',
                 len(rows),totals['passed'],totals['partial'],totals['warning'],totals['failed'],
                 sum(n for k,n in totals.items() if k not in ('passed','partial','warning','failed','skipped')))
        if totals['skipped']:log.info('待删除目录跳过 %d 个画廊，未检查或下载。',totals['skipped'])
    problems=[row for row in rows if row.get('status') not in ('passed','partial','skipped')]
    log.info('════════════ 本轮需要处理的链接：%d ════════════',len(problems))
    deferred = [r for r in problems if r.get('status')=='deferred']
    if deferred:
        log.warning('[暂缓] %d 个后续任务未执行，详见 pending_urls.txt',len(deferred))
        problems = [r for r in problems if r.get('status')!='deferred']
        if not problems:return
    if not problems:log.info('本轮任务无未解决的失败或警告。');return
    labels={'paused':'暂停','deferred':'暂缓','failed':'失败','interrupted':'需恢复','not-started':'未执行','warning':'需处理','unmapped':'映射不明'}
    for index,row in enumerate(problems,1):
        status=row.get('status','failed');emit=log.error if status=='failed' else log.warning
        emit('[%d/%d %s] GID:%s | %s',index,len(problems),labels.get(status,status),row.get('gid',''),row.get('title') or '未取得作品标题')
        cleanup=row.get('cleanup') or {}
        default='图片已验证，清理或命名需复核' if status=='warning' else '任务未完成'
        if status=='warning' and cleanup.get('retained_files') and not cleanup.get('failed_files'):
            default='图片已验证，保留 %d 个文件，未执行这些文件的删除'%cleanup['retained_files']
        emit('原因：%s',row.get('error') or default)
        local = row.get('local_gallery')
        if local:
            from .unavailable import LABELS
            emit('失效画廊本地检查：%s，%s/%s 页；线上画质未知。%s',
                 LABELS.get(local['status'],local['status']), local.get('valid',0), local.get('total') or '?', local.get('reason',''))
        if row.get('quality'):
            by_reason={}
            for page,reason in row['quality'].get('issues',{}).items():
                by_reason.setdefault(reason,[]).append(int(page))
            for reason,pages in by_reason.items():
                emit('画质：%s（%d 页）%s%s',reason,len(pages),'、'.join(map(str,sorted(pages)[:16])), '…详见报告' if len(pages)>16 else '')
        if row.get('images_complete'):
            emit('图片已验证完整。' if status=='warning' else '图片已验证完整；剩余步骤仍需恢复。')
        if row.get('valid') is not None and row.get('total') is not None:emit('已验证：%s/%s；未检查不等同于缺失。',row['valid'],row['total'])
        if row.get('errors'):emit('确认有问题的页码：%s','、'.join(sorted(row['errors'],key=lambda key:int(key) if str(key).isdigit() else -1)))
        if row.get('cleanup'):log_groups(row['cleanup'],log)
        if row.get('image_naming',{}).get('unmapped'):emit('存在未确定页序的额外文件；保留，不猜测或重下。')
        emit('URL：%s',row.get('url',''))
        if row.get('input_url') and row['input_url']!=row.get('url'):emit('输入URL：%s',row['input_url'])
    log.info('════════════ 问题链接汇总结束 ════════════')


def reports_for_run(path,code):
    """Corrupt/missing detailed reports never turn a failed launcher into success."""
    path=Path(path)
    try:
        rows=json.loads((path/'check_report.json').read_text(encoding='utf-8'))
        if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):raise ValueError('invalid report rows')
    except (OSError,ValueError):
        try:
            batch=json.loads((path/'batch_result.json').read_text(encoding='utf-8'));rows=batch.get('outcomes',[])
            if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):rows=[]
        except (OSError,ValueError):rows=[]
    if not rows:
        try:urls=[url.strip() for url in (path/'failed_urls.txt').read_text(encoding='utf-8-sig').splitlines() if url.strip()]
        except OSError:urls=[]
        rows=[dict(status='failed',url=url,error='未生成有效任务结果；请查看本轮启动/任务日志') for url in urls]
    if not rows or (code and all(row.get('status') in ('passed','partial','skipped') for row in rows)):
        rows.append(dict(status='failed' if code else 'warning',url='',error='批次结果缺失或退出异常，不能据此确认全部成功；请查看本轮日志'))
    for row in rows:
        if row.get('phase')=='not-started':row['status']='not-started'
    return rows
