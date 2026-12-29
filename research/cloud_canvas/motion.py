"""Move a real browser pointer while the edit is in flight, one input at a time."""
import time
from math import ceil
from statistics import median

from pathlib import Path

HERE=Path(__file__).resolve().parent


class Motion:
    def __init__(self,page):
        self.page=page
        self.finished=False
        page.expose_function('motionSettled',self._finish)
        page.add_script_tag(path=HERE/'motion.js')
        self.points=page.evaluate('canvasMotion.points()')

    def _finish(self):
        self.finished=True

    def arm(self):
        self.finished=False
        self.page.evaluate('canvasMotion.arm()')

    def drive(self,flow_id,included):
        page=self.page
        page.evaluate('([id,add])=>canvasMotion.drive(id,add)',[flow_id,included])
        acknowledgments=[]
        start=time.monotonic()
        while not self.finished:
            t=time.monotonic()
            if t-start>140:
                raise TimeoutError('renderer did not settle')
            point=self.points[len(acknowledgments)%len(self.points)]
            page.mouse.move(*point)
            elapsed=(time.monotonic()-t)*1000
            acknowledgments.append(elapsed)
            # Limit to 60 Hz. Never queue a backlog against a blocked renderer.
            if elapsed<1000/60 and not self.finished:
                page.wait_for_timeout(1000/60-elapsed)
        sample=page.evaluate('canvasMotion.collect()')
        assert not sample.get('failure'),sample
        moves=sample['motion']
        v=sorted(acknowledgments)
        moves['host']={'count':len(v),'median':median(v),'p95':v[ceil(.95*len(v))-1],'worst':v[-1]}
        assert moves['moves']>=4 and moves['range'][1]-moves['range'][0]>40,moves
        return sample


    def neutral(self):
        page=self.page
        page.mouse.move(8,8)
        page.wait_for_function('!state.graphView.hoveredAccount && !state.graphView.hoveredEdge')
        page.evaluate('()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(true))))')
        return {**page.evaluate('sceneDigest()'),**page.evaluate('clarity()')}
