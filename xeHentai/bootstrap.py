"""Shared process bootstrap for the two scripts and the installed console command."""
import importlib
from multiprocessing import freeze_support
from pathlib import Path
import sys

from .version import ROOT
from .updater.archive import POINTER, pending, standalone


def legacy_warning(path):
    if Path(path).is_file():
        print('Ignoring incompatible legacy src.zip; use a verified fork release.', file=sys.stderr)


def activate(path, profile):
    """Import one coherent package, including child processes. Roll back on import failure."""
    original = {k:v for k,v in sys.modules.items() if k=='xeHentai' or k.startswith('xeHentai.')}
    sys.path.insert(0, str(path))
    for name in original:
        del sys.modules[name]
    try:
        cli = importlib.import_module('xeHentai.cli')
        args, settings, sources, selected = profile
        values, origins = settings.copy(), sources.copy()
        # Retain explicit preferences and resolved paths. Apply current package defaults.
        for field, default in cli.config_loader.defaults().items():
            if field not in values or (origins.get(field)=='project-default'
                                       and field not in cli.config_loader.PATHS):
                values[field] = default
                origins[field] = 'project-default'
        cli.config_loader.validate(values)
        return cli, (args, values, origins, selected)
    except BaseException:
        sys.path.pop(0)
        for name in list(sys.modules):
            if name=='xeHentai' or name.startswith('xeHentai.'):
                del sys.modules[name]
        sys.modules.update(original)
        raise


def main():
    freeze_support()
    legacy_warning(ROOT/'src.zip')
    from . import cli
    if not standalone() or not (ROOT/POINTER).is_file():
        return cli.start()
    profile = cli.startup_profile()
    args, values, _, _ = profile
    mode = args.auto_update or values['auto_update']
    beta = args.update_beta_channel if args.update_beta_channel is not None else values['update_beta_channel']
    if mode == 'download':
        try:
            path = pending(beta, run=args.run_directory or args.finish_launcher)
            if path:
                cli, profile = activate(path, profile)
        except Exception as exc:
            print('Ignoring incompatible update: %s' % exc, file=sys.stderr)
    return cli.start(profile)
