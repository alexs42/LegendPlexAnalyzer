from pathlib import Path
import os

def test():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ['CHROME'],args=['--no-sandbox','--disable-background-networking','--disable-breakpad'],env=dict(os.environ,HOME=str(Path.cwd()/'run/v3')))
        try:
            p=browser.new_page(viewport=dict(width=1440,height=900))
            errors=[]
            p.on('pageerror',lambda error:errors.append(str(error)))
            p.goto(Path('review3.html').absolute().as_uri(),wait_until='domcontentloaded')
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
            p.screenshot(path='work/v3/player-test.png')
            p.click('#motion')
            p.click('[data-cue="A6"]')
            if p.evaluate('() => !video.error'):
                p.wait_for_function('video.readyState>=2 && !video.seeking')
                p.click('#play')
                p.wait_for_function('video.currentTime>46.4')
                p.click('#play')
                p.wait_for_function('video.paused')
            p.screenshot(path='work/v3/player-movie.png')
            assert not errors,errors
        finally:browser.close()

test()
