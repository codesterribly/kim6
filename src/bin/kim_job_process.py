"""KDialog adapter for owned codec/delegate groups; stdout/stdin stay streaming.

The dispatcher still owns publication and stage cleanup. This adapter waits for
its process group to stop before returning, including when the dialog vanishes.
"""
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

from kim_process import owned_exit, stop_owned_group


def main():
    workspace=Path(sys.argv[1]); command=sys.argv[2:]
    publication = command[:1] == ['--publication']
    if publication:
        _, reference, *command = command
        ref = reference.split()
    else:
        ref = (workspace/'job.ref').read_text().strip().split()
    bus_error = None
    bus=shutil.which('qdbus') or shutil.which('qdbus6') or '/usr/lib/qt6/bin/qdbus'
    def call(*args):
        try: return subprocess.run([bus,*ref,*args],capture_output=True,text=True,timeout=3)
        except (OSError,subprocess.TimeoutExpired): return None
    def stopped():
        nonlocal bus_error
        if (workspace/'job.cancelled').exists(): return True
        reply=call('wasCancelled')
        if reply is None or reply.returncode != 0:
            bus_error = 'unavailable'
        elif reply.stdout.strip() not in ('true', 'false'):
            bus_error = 'malformed'
        else:
            return reply.stdout.strip() == 'true'
        return True
    stage_file=workspace/'job.stage'
    displayed = command
    if len(displayed) >= 6 and Path(displayed[1]).name == 'kim_process.py' and displayed[2] == 'run-stdin':
        displayed = displayed[5:]
    if len(displayed) >= 3 and Path(displayed[1]).name == 'kim_psd_source.py':
        displayed = displayed[2:]
    tool = Path(displayed[0]).name
    stage='Copying source' if tool in ('cp', 'cat') else 'Validating copied bytes' if tool=='cmp' else 'Inspecting video' if tool=='ffprobe' else 'Reading metadata' if tool=='exiftool' else 'Inspecting image' if tool=='identify' or 'identify' in displayed[1:2] else 'Checking / updating metadata' if any('metadata.py' in a or 'verify.py' in a for a in command) else 'Processing image'
    if tool=='exiftool' and any('=' in a or a=='-o' for a in command[1:]): stage='Updating metadata'
    # ffprobe inspects both videos and animated images.
    # Choose terminology from the active operation, without
    # changing progress messages for ordinary video actions.
    if tool == 'ffprobe':
        try:
            active_label = (
                (workspace / 'job.label')
                .read_text(encoding='utf-8')
                .lower()
            )
        except OSError:
            active_label = ''

        if any(term in active_label for term in (
            'animated png',
            'animated gif',
            'apng',
            'animation',
        )):
            stage = 'Inspecting animation'

    if not publication:
        stage_file.write_text(stage)
    previous=''; interrupted=False
    child=None
    def interrupt(*_):
        nonlocal interrupted
        interrupted=True
    for signum in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP): signal.signal(signum,interrupt)
    try:
        if stopped() or interrupted: interrupted=True; return 130
        child=subprocess.Popen(command,start_new_session=True)
        while owned_exit(child) is None:
            if interrupted or stopped(): interrupted=True; break
            if not publication and stage_file.exists():
                stage = stage_file.read_text()
            if not publication and stage!=previous:
                label=(workspace/'job.label').read_text() if (workspace/'job.label').exists() else ''
                call('setLabelText',label+'\n'+stage)
                with (workspace/'job.events').open('a') as log: log.write(json.dumps({'stage':stage,'label':label})+'\n')
                previous=stage
            time.sleep(.1)
        if interrupted: return 130
        # Recheck after an otherwise successful tool, before caller publication.
        if stopped() or interrupted:
            interrupted = True
            return 130
    finally:
        try:
            if interrupted:
                if publication and bus_error:
                    (workspace/'monitor.bus-error').write_text(bus_error)
                else:
                    (workspace/'job.cancelled').touch()
                    if not publication:
                        call('setLabelText','Cancelling current operation… Waiting for cleanup.')
        finally:
            if child is not None:
                try:
                    stop_owned_group(child)
                finally:
                    child.wait()
    if interrupted:
        return 130
    return child.returncode if child.returncode >= 0 else 128 - child.returncode


if __name__=='__main__': raise SystemExit(main())
