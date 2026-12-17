"""One configuration pipeline: packaged defaults -> selected user file -> CLI.

No cookies/URL files or output directories are read/created by this module.
"""
import copy
import os
from pathlib import Path
import runpy
import types

from . import config as defaults_file

ALIASES = {
 'manifest': {'auto_compact':'manifest_auto_compact','compression_level':'manifest_compression_level','max_decoded_mib':'manifest_max_decoded_mib'},
 'paths': {'download_dir':'dir','runtime_dir':'runtime_dir','urls_file':'urls_file','cookie_file':'cookie_file','aliases_file':'name_aliases_file'},
 'download': {'threads':'download_thread_cnt','scan_threads':'scan_thread_cnt','timeout_seconds':'download_timeout','range':'download_range','original_resolution':'download_ori'},
 'network': {'proxies':'proxy','image_proxy':'proxy_image','images_only_proxy':'proxy_image_only','request_retries':'request_retries','metadata_timeout_seconds':'metadata_timeout_seconds'},
 'gallery_naming': {'template':'gallery_name','japanese_title':'jpn_title','conflict':'gallery_name_conflict','list_separator':'name_list_separator','max_values':'name_max_values'},
 'image_naming': {'mode':'image_name_mode','page_number_digits':'image_index_width','check_existing_filenames':'check_image_names','auto_rename_existing':'rename_existing_images'},
 'name_limits': {'truncate':'name_truncate','truncate_mode':'name_truncate_mode','directory_utf8_bytes':'dir_name_max_utf8_bytes','smb_directory_utf8_bytes':'smb_dir_name_max_utf8_bytes','file_utf8_bytes':'file_name_max_utf8_bytes','path_utf16_units':'path_max_utf16_units'},
 'images': {'format':'image_format','quality':'image_quality'},
 'verification': {'enabled':'verify_images','level':'verify_level','mode':'verify_mode','cores':'verify_cores','cpu_list':'verify_cpu_list','originals':'verify_originals','io_threads':'verify_io_threads','prefetch_mib':'verify_prefetch_mib','pipeline':'verify_pipeline'},
 'background_precheck': {'enabled':'background_precheck_enabled','lookahead':'background_precheck_lookahead','log_path':'background_precheck_log','metadata_ttl_seconds':'background_metadata_ttl_seconds','request_retries':'background_request_retries','timeout_seconds':'background_timeout_seconds'},
 'logging': {'keep_recent_runs':'log_keep_recent_runs','console_details':'log_console_details','replay_diagnostics':'replay_diagnostics','verbosity':'log_verbose','log_path':'log_path','mirror_path':'log_mirror'},
 'cleanup': {'after_success':'cleanup_temp_after_success','original_backup_policy':'original_backup_policy','keep_check_cache_after_success':'keep_check_cache_after_success'},
 'archive': {'enabled':'make_archive'},
 'launcher': {'batch_reuse':'batch_reuse'},
 'advanced': {'runtime_enabled':'runtime_enabled','sequential_galleries':'sequential_galleries','checkpoint_interval_seconds':'verify_checkpoint_interval_seconds','progress_interval_seconds':'verify_progress_interval_seconds'},
}
PATHS={'dir','finished_dir','pending_delete_dir','runtime_dir','urls_file','cookie_file','name_aliases_file','log_path','log_mirror','background_precheck_log'}
SECRETS={'cookie','key','rpc_secret','password','username'}


def defaults():
    return copy.deepcopy({key:value for group in defaults_file.CONFIG.values() for key,value in group.items()})


def resolve(options=None):
    result=defaults()
    result.update(options or {})
    return result


def _expand(path, base, program):
    if path is None:return None
    if not isinstance(path,(str,os.PathLike)):raise ValueError('path must be a string or None')
    value=str(path).replace('{program_dir}',str(program)).replace('{config_dir}',str(base))
    target=Path(value).expanduser()
    return str(target if target.is_absolute() else base/target)


def _seed(target, source=None):
    """Create one missing input without touching existing or concurrent files."""
    if target.exists() or target.is_symlink():
        return
    content = source.read_bytes() if source is not None else b''
    try:
        with target.open('xb') as stream:
            stream.write(content)
    except FileExistsError:
        return
    print('已初始化个人文件：%s' % target.name)


def _choose_profile(program, path, discover, launcher):
    import sys
    personal = program / 'User' / 'config.py'
    legacy = program / 'config.py'
    requested = path or (os.environ.get('XEH_CONFIG_FILE') if discover else None)
    standard = requested and Path(requested).expanduser().absolute() == personal
    if requested and not standard:
        return requested
    if not requested and not discover:
        return None
    if personal.exists() or personal.is_symlink():
        if legacy.is_file():
            print('发现两份个人配置，使用 User/config.py，忽略根目录 config.py。', file=sys.stderr)
        return personal
    if legacy.is_file() and (not requested or launcher):
        if launcher:
            print('沿用旧版根目录 config.py 和原输入路径。', file=sys.stderr)
        return legacy
    if launcher and standard:
        _seed(personal, program / 'examples' / 'config.example.py')
        return personal
    return requested


def _seed_inputs(program, values):
    folder = program / 'User'
    for key, name in (('urls_file', 'urls.txt'), ('cookie_file', 'cookie.txt'),
                      ('name_aliases_file', 'naming_aliases.local.json')):
        target = folder / name
        if not values.get(key) or Path(values[key]) != target:
            continue  # Do not create files at custom or remote paths.
        previous = program / name
        template = program / 'examples' / 'naming_aliases.json' if key == 'name_aliases_file' else None
        _seed(target, previous if previous.is_file() and not previous.is_symlink() else template)


def load(path=None, *, discover=True, launcher=False):
    values=defaults();origins={key:'project-default' for key in values}
    from .version import ARCHIVE, ROOT
    program=ROOT if ARCHIVE else Path(__file__).resolve().parent.parent
    selected = _choose_profile(program, path, discover, launcher)
    if selected:
        source=Path(selected).expanduser().resolve()
        if not source.is_file():raise ValueError('configuration file does not exist: '+str(source))
        if source==Path(defaults_file.__file__).resolve():raise ValueError('select a user config.py, not the packaged default file')
        namespace=runpy.run_path(str(source))
        provided={}
        if 'CONFIG' in namespace:
            tree=namespace['CONFIG']
            if not isinstance(tree,dict):raise ValueError('CONFIG must be a grouped dictionary')
            for section,fields in tree.items():
                if section not in defaults_file.CONFIG:raise ValueError('unknown configuration section: '+str(section))
                if not isinstance(fields,dict):raise ValueError('configuration section must be a dictionary: '+section)
                for field,value in fields.items():
                    key=ALIASES.get(section,{}).get(field,field)
                    if key not in defaults_file.CONFIG[section]:raise ValueError('unknown configuration field: %s.%s'%(section,field))
                    if key in provided and provided[key]!=value:raise ValueError('conflicting configuration aliases: '+key)
                    provided[key]=value
        else:
            for key,value in namespace.items():
                if key.startswith('_') or isinstance(value,types.ModuleType):continue
                if key not in values:raise ValueError('unknown legacy configuration field: '+key)
                provided[key]=value
        if 'download_ori' in provided:
            legacy = provided['download_ori']
            if type(legacy) is not bool:
                raise ValueError('download_ori must be True or False')
            if 'download_quality' in provided and legacy != (provided['download_quality'] != 'standard'):
                raise ValueError('conflicting download_ori and download_quality')
            provided.setdefault('download_quality', 'prefer-original' if legacy else 'standard')
        if 'download_quality' in provided:
            provided['download_ori'] = provided['download_quality'] != 'standard'
        for key,value in provided.items():
            values[key]=value;origins[key]=str(source)
            if key in ('finished_dir','pending_delete_dir') and value is not None and not str(value).strip():
                raise ValueError(key+' cannot be empty; use None to disable')
            if key in PATHS and value is not None:values[key]=_expand(value,source.parent,program)
        selected=str(source)
    # Default runtime is anchored to the program, other original defaults keep their semantics.
    values['runtime_dir']=_expand(values['runtime_dir'],program,program)
    validate(values)
    if launcher and selected and Path(selected) == program / 'User' / 'config.py':
        _seed_inputs(program, values)
    return values,origins,selected


def validate(values):
    from .gallery_roots import validate_paths
    validate_paths(values)
    if type(values['manifest_compression_level']) is not int or not 0<=values['manifest_compression_level']<=9:raise ValueError('manifest_compression_level must be 0..9')
    if type(values['manifest_max_decoded_mib']) is not int or not 1<=values['manifest_max_decoded_mib']<=1024:raise ValueError('manifest_max_decoded_mib must be 1..1024')
    limit = values.get('smb_dir_name_max_utf8_bytes')
    if limit is not None and (type(limit) is not int or limit < 32):
        raise ValueError('smb_dir_name_max_utf8_bytes must be None or an integer >= 32')
    from .quality_policy import validate as validate_quality, LIMITS
    validate_quality(values)
    for key in ('unknown_response_max_resume_attempts','gallery_retry_rounds','batch_retry_rounds'):
        if type(values[key]) is not int or values[key] < 0:
            raise ValueError(key+' must be a non-negative integer')
    if values['unknown_response_initial_wait_seconds'] > values['unknown_response_max_wait_seconds']:
        raise ValueError('unknown response wait bounds')
    for key in ('partial_checkpoint_seconds','partial_checkpoint_mib',
                'unknown_response_initial_wait_seconds','unknown_response_max_wait_seconds',
                'site_anomaly_threshold','site_anomaly_window_seconds','site_short_response_bytes',
                'site_wait_progress_seconds','site_wait_log_interval_seconds','diagnostic_preview_max_bytes'):
        if type(values[key]) is not int or values[key]<1:
            raise ValueError(key+' must be a positive integer')
    for key in ('image_request_interval','metadata_request_interval'):
        v=values[key]
        if v is not None and (type(v) not in (float,int) or not 0 < v < float('inf')):
            raise ValueError(key+' must be positive seconds or None')
    if values['adaptive_recovery_mode'] not in ('immediate','gradual'):
        raise ValueError('adaptive_recovery_mode must be immediate or gradual')
    for key,limit in (('background_directory_lookahead',128),('background_manifest_lookahead',64),
                      ('background_metadata_lookahead',32),('background_local_workers',8),
                      ('background_metadata_workers',4)):
        if type(values[key]) is not int or not 1<=values[key]<=limit:
            raise ValueError('%s must be 1..%d'%(key,limit))
    if values['background_request_priority'] not in ('low','normal'):
        raise ValueError('invalid background_request_priority')
    for key in ('network_retry_wait_seconds', 'network_retry_max_wait_seconds',
                'low_speed_grace_seconds', 'adaptive_recovery_window_seconds'):
        if type(values[key]) is not int or values[key] < 1:
            raise ValueError(key+' must be positive seconds')
    if values['network_retry_wait_seconds'] > values['network_retry_max_wait_seconds']:
        raise ValueError('invalid network retry interval bounds')
    if values['max_image_url_refreshes'] < 0 or values['max_image_url_refreshes'] > 10:
        raise ValueError('max_image_url_refreshes must be between 0 and 10')
    base=defaults()
    for key,default in base.items():
        value=values.get(key,default)
        if key in LIMITS and value is None:continue
        if isinstance(default,bool) and type(value) is not bool:raise ValueError('%s must be True or False'%key)
        if type(default) is int and type(value) is not int:raise ValueError('%s must be an integer'%key)
    for key in ('log_keep_recent_runs','request_retries','worker_request_retries','background_request_retries','background_timeout_seconds','metadata_timeout_seconds'):
        if values[key]<1:raise ValueError('%s must be positive'%key)
    for key in ('verify_checkpoint_interval_seconds','verify_progress_interval_seconds','background_metadata_ttl_seconds'):
        if not isinstance(values[key],(int,float)) or isinstance(values[key],bool) or values[key]<=0:raise ValueError('%s must be positive seconds'%key)
    if values['verify_scheduler'] not in ('adaptive', 'legacy'):
        raise ValueError('verify_scheduler must be adaptive or legacy')
    if not 0 <= values['verify_background_share_percent'] <= 100:
        raise ValueError('verify_background_share_percent must be 0..100')
    if values['unavailable_gallery_local_policy'] not in ('off', 'check', 'verified-duplicates'):
        raise ValueError('invalid unavailable_gallery_local_policy')
    if values['legacy_cleanup_policy'] not in ('report','duplicates','verified','complete'):
        raise ValueError('legacy_cleanup_policy must be report, duplicates, verified or complete')
    if not 0 <= values['cleanup_log_examples'] <= 20:
        raise ValueError('cleanup_log_examples must be 0..20')
    if values['original_backup_policy'] not in ('always','converted-only','never'):raise ValueError('original_backup_policy must be always, converted-only or never')
    if values['original_backup_policy']=='never' and values['verify_originals'] and values['image_format']!='original':raise ValueError('cannot verify discarded converted originals; use converted-only or always')
    if not isinstance(values['proxy'],list) or any(not isinstance(item,str) for item in values['proxy']):raise ValueError('proxy must be a list of strings')
    if values.get('download_range') is not None and not isinstance(values['download_range'],(str,list,tuple)):raise ValueError('download_range must be a range string or list of pairs')
    ranges=values.get('download_range')
    if isinstance(ranges,(list,tuple)):
        if any(not isinstance(pair,(tuple,list)) or len(pair)!=2 or any(type(n) is not int for n in pair) or pair[0]<1 or pair[1]<pair[0] for pair in ranges):raise ValueError('download_range pairs require positive start <= end')
    for key in ('verify_auto_parallel_core_limit','verify_auto_io_thread_limit'):
        if values[key]<1:raise ValueError(key+' must be positive')
    if values['download_thread_cnt']<1 or values['scan_thread_cnt']<1 or values['download_timeout']<=0:raise ValueError('download threads and timeout must be positive')


def redact(values):
    def safe(key,value):
        if key in SECRETS:return '<redacted>' if value else value
        if isinstance(value,dict):return {k:safe(k,v) for k,v in value.items()}
        if key=='proxy' and value:
            from urllib.parse import urlsplit,urlunsplit
            result=[]
            for url in value:
                parsed=urlsplit(url)
                result.append(urlunsplit(parsed._replace(netloc=('<redacted>@'+parsed.netloc.rsplit('@',1)[-1]) if '@' in parsed.netloc else parsed.netloc)))
            return result
        return value
    return {key:safe(key,value) for key,value in values.items() if not key.startswith('_')}


def grouped(values):
    return {section:{key:values[key] for key in fields if key in values} for section,fields in defaults_file.CONFIG.items()}
