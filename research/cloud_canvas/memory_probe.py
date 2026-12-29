"""Sample only this harness process and its local Chromium descendants.

The observer is a separate Python process. A busy application thread can
hold the interpreter lock for longer than a nominal sampling interval.
"""

import json
import os
from pathlib import Path
import select
import subprocess
import sys
import time

import psutil


class Peak:
    def __init__(self):
        self.data = None

    def __enter__(self):
        self.data = None
        self.proc = subprocess.Popen(
            [sys.executable, '-B', str(Path(__file__).resolve()), str(os.getpid())],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            if (
                not select.select([self.proc.stdout], [], [], 15)[0]
                or self.proc.stdout.readline() != 'ready\n'
            ):
                raise RuntimeError('RSS observer did not start')
        except BaseException:
            self.finish()
            raise
        return self

    def finish(self):
        try:
            # Closing the command pipe also stops the observer if its parent exits.
            output, _ = self.proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.communicate()
            raise
        if self.proc.returncode:
            raise RuntimeError(f'RSS observer failed with status {self.proc.returncode}')
        return output

    def __exit__(self, *ignored):
        self.data = json.loads(self.finish())

    def results(self):
        if self.data is None:
            raise RuntimeError('Incomplete observation')
        data = self.data
        browser, runner, combined = (data[k] for k in ('peakRss', 'runnerRss', 'combinedRss'))
        assert min(browser, runner) > 0 and max(browser, runner) <= combined <= browser + runner
        assert data['rssSamples'] >= 2 and data['rssWorstGapMs'] > 0
        return dict(data)


def observe():
    if sys.argv[1:] != [str(os.getppid())] or os.getppid() <= 1:
        raise SystemExit('Launch from the harness')
    root = psutil.Process(int(sys.argv[1]))
    maximum = runner = combined = slowest = count = 0
    last = time.monotonic()
    finished = False
    while True:
        rss = 0
        for child in root.children(recursive=True):
            try:
                if 'chrom' in child.name().lower():
                    rss += child.memory_info().rss
            except psutil.NoSuchProcess:
                continue
        now = root.memory_info().rss
        maximum = max(maximum, rss)
        runner = max(runner, now)
        combined = max(combined, now + rss)
        count += 1
        t = time.monotonic()
        slowest = max(slowest, t - last)
        last = t
        if count == 1:
            print('ready', flush=True)
        if finished:
            break
        finished = bool(select.select([sys.stdin], [], [], 0.1)[0])
    print(
        json.dumps(
            dict(
                peakRss=maximum,
                runnerRss=runner,
                combinedRss=combined,
                rssSamples=count,
                rssWorstGapMs=slowest * 1000,
                rssObserver='child',
            )
        ),
        flush=True,
    )


if __name__ == '__main__':
    observe()
