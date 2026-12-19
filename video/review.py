"""Build a self-contained index with local links to the picture, script and QA stills."""
from pathlib import Path
from score import cues,chapters,description,parts
import json,os,sys
def write_review():
    rows=[]
    for c in cues:
        ch=c['chapter']
        name='Cold open' if ch=='LegendPlex Analyzer' else ch
        shots=[[a/30,description(c,j,v) if v else c['what'] if c['text'] else chapters[ch]['kicker']] for j,(a,b,v) in enumerate(parts(c))]
        rows.append([c['start'],c['id'] if c['text'] else 'Card',name,c['text'] or chapters[ch]['kicker'],shots])
    html=Path('player.template').read_text()
    Path('review.html').write_text(html.replace('___TIMELINE___',json.dumps(rows,ensure_ascii=False).replace('</','<\\/')).replace('___LENGTH___',str(cues[-1]['stop']/30)))
def test():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ['CHROME'],args=['--no-sandbox','--disable-background-networking','--disable-breakpad'],env=dict(os.environ,HOME=str(Path.cwd()/'run')))
        try:
            p=browser.new_page(viewport=dict(width=1440,height=900))
            errors=[]
            p.on('pageerror',lambda error:errors.append(str(error)))
            p.goto(Path('review.html').absolute().as_uri(),wait_until='domcontentloaded')
            p.wait_for_function('document.querySelector("video").readyState>0 || document.querySelector("video").error!=null')
            print('Playback capability',p.evaluate('() => [video.readyState,video.duration,video.error?.message]'))
            p.click('[data-cue="D2"]')
            p.wait_for_timeout(600)
            p.click('#stills')
            p.wait_for_function('document.querySelector("#frame").naturalWidth===1280')
            assert 'D2' in p.inner_text('#scene')
            p.click('#next')
            p.click('[data-cue="R7"]')
            p.wait_for_timeout(400)
            assert 'R7' in p.inner_text('#scene')
            p.screenshot(path='work/player-test.png')
            p.click('#motion')
            p.click('[data-cue="A6"]')
            if p.evaluate('() => !video.error'):
                p.wait_for_function('video.readyState>=2 && !video.seeking')
                p.click('#play')
                p.wait_for_function('video.currentTime>52.9')
                p.click('#play')
                p.wait_for_function('video.paused')
            p.screenshot(path='work/player-movie.png')
            assert not errors,errors
        finally:browser.close()
if __name__=='__main__':
    write_review()
    if '--test' in sys.argv:test()
