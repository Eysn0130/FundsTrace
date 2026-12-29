"""Exercise observer lifecycle and sampling when the runner holds the GIL."""

import argparse
import json
import sys
import time

from playwright.sync_api import sync_playwright

from memory_probe import Peak


def check(browser_path):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=browser_path)
        page = browser.new_page()
        page.set_content('<canvas></canvas>')
        page.evaluate("document.querySelector('canvas').getContext('2d').fillRect(0,0,10,10)")
        probe = Peak(timeline=True)
        normal = sys.getswitchinterval()
        try:
            sys.setswitchinterval(10)
            with probe:
                start = time.monotonic()
                # Deliberately hold this interpreter while Chromium stays live.
                while time.monotonic() - start < 1.25:
                    pass
                end = time.monotonic()
        finally:
            sys.setswitchinterval(normal)
        row = probe.results()
        print(json.dumps(row))
        assert row['rssObserver'] == 'child' and row['rssSamples'] >= 6
        assert row['rssWorstGapMs'] < 625
        during = probe.window(start, end)
        assert 'timeline' not in row and 6 <= during['rssSamples'] <= row['rssSamples']
        assert 0 < during['rssWorstGapMs'] < 625
        for key in ('peakRss', 'runnerRss', 'combinedRss'):
            assert 0 < during[key] <= row[key]
        assert probe.proc.poll() == 0
        try:
            with probe:
                raise ValueError('synthetic failure')
        except ValueError as error:
            assert str(error) == 'synthetic failure'
        assert probe.proc.poll() == 0
        print(json.dumps(probe.results()))
        try:
            probe.window(start, end)
            raise AssertionError('old samples retained')
        except ValueError:
            pass
        ordinary = Peak()
        with ordinary:
            page.evaluate('1+1')
        assert not ordinary.samples and ordinary.results()['rssSamples'] >= 2
        browser.close()


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--browser', default='/usr/bin/chromium')
    check(cli.parse_args().browser)
