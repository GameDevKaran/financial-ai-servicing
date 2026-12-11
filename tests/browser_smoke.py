"""Optional browser smoke test: requires playwright and a Chromium executable.
Run from repo root: python -m tests.browser_smoke
The browser speech provider is not invoked; voice transcript transport is tested separately.
"""
import os, subprocess, sys, time, socket, tempfile, json
from pathlib import Path
import httpx
from playwright.sync_api import sync_playwright

OPERATOR_PASSWORD = "isolated-browser-operator-password"

def verify_message_editor(page, url):
    page.goto(url + "/ops/knowledge")
    page.locator("#edit-messages").click()
    assert page.locator("#save-messages").is_visible()
    assert page.locator("#publish").count() == 0
    assert page.locator("[data-topic]").count() == 0
    reply = page.locator('[data-message="greeting"] [data-reply]')
    reply.fill("Welcome. How may I help you today?")
    page.locator("#save-messages").click()
    page.get_by_text("Service messages saved.", exact=False).wait_for()
    page.reload()
    assert reply.input_value() == "Welcome. How may I help you today?"
    reply.fill("Payment completed for ₹500.")
    page.locator("#save-messages").click()
    page.get_by_text("greeting: replies must be short public text", exact=False).wait_for()
    page.locator('#messages-form button[type="reset"]').click()
    assert reply.input_value() == "Welcome. How may I help you today?"
    page.get_by_text("Back to knowledge library").click()
    assert page.locator("#publish").count() == 0
    assert page.get_by_text("No unpublished changes.").is_visible()


def main():
    root=Path(__file__).resolve().parents[1]
    (root/'data').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root/'data') as tmp, socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]; sock.close()
        url=f'http://127.0.0.1:{port}'
        p=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',str(port),'--log-level','warning'],env={**os.environ,'DATA_PATH':str(Path(tmp)/'ui.db'),'AI_MODE':'local','AI_API_KEY':'','AUDIO_API_KEY':'','AI_BASE_URL':'https://api.openai.com/v1','KNOWLEDGE_RELEASE_PATH':str(Path(tmp)/'published'),'OPS_PASSWORD':OPERATOR_PASSWORD,'DATABASE_URL':'','QDRANT_URL':'','REDIS_URL':'','OTEL_EXPORTER_OTLP_TRACES_ENDPOINT':''})
        try:
            for _ in range(100):
                try:
                    if httpx.get(url+'/api/health').is_success: break
                except httpx.HTTPError: pass
                time.sleep(.05)
            else: raise RuntimeError('Server did not start')
            with sync_playwright() as pw:
                exe=os.getenv('CHROMIUM_PATH')
                browser=pw.chromium.launch(headless=True,**({'executable_path':exe} if exe else {}),args=['--no-sandbox'])
                page=browser.new_page(viewport={'width':1440,'height':900}); errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                # Synthetic recognition events only; no microphone or speech provider.
                page.add_init_script("""() => {
                    window.__recognitionAttempts = 0;
                    window.__spoken = [];
                    Object.defineProperty(window, 'speechSynthesis', {value: {
                        getVoices: () => [
                            {name:'Cloud Natural', lang:'en-IN', localService:false},
                            {name:'Local basic', lang:'en-IN', localService:true},
                            {name:'Local Natural', lang:'en-IN', localService:true}
                        ],
                        addEventListener() {}, cancel() {},
                        speak(u) { window.__spoken.push({text:u.text, voice:u.voice.name}); u.onstart?.(); u.onstart?.(); }
                    }});
                    window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
                    window.SpeechRecognition = class {
                        start() { window.__recognitionAttempts++; window.__recognizer = this; this.onstart?.(); }
                        abort() { this.onend?.(); }
                    };
                    window.__utter = (text, final = true) => {
                        const result = [{transcript: text}]; result.isFinal = final;
                        window.__recognizer.onresult({resultIndex: 0, results: [result]});
                    };
                }""")
                page.goto(url);page.locator('#profile').fill('CUST-1001');page.locator('#pin').fill('2468');page.get_by_role('button',name='Open workspace').click();page.get_by_text('Welcome, Aarav.').wait_for()
                assert page.locator('#privacyNotice').is_visible()
                def geometry():
                    return page.evaluate("""() => ['.conversation','.side','#messages','#examples','#chatForm'].map(s => { const r=document.querySelector(s).getBoundingClientRect();return [r.width,r.height]; })""")
                for size in ({'width':1440,'height':900},{'width':390,'height':844}):
                    page.set_viewport_size(size)
                    page.locator('#loanTab').click();loan=geometry()
                    page.locator('#cardTab').click();card=geometry()
                    assert all(abs(a-b)<=1 for x,y in zip(loan,card) for a,b in zip(x,y)),(size,loan,card)
                    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                page.set_viewport_size({'width':1440,'height':900});page.locator('#loanTab').click()
                page.locator('#mic').click();page.wait_for_function('window.__recognitionAttempts === 1')
                assert not page.locator('#prompt').is_visible() and not page.locator('#send').is_visible()
                page.evaluate("window.__utter('What is my', false)");assert 'What is my' in page.locator('#interimText').inner_text()
                assert page.evaluate("spokenText('Pay ₹2,000.05. EMI on 2026-12-18.')") == 'Pay 2000 rupees and 5 paise. E M I on 18 December 2026.'
                page.evaluate("window.__utter('What is my loan balance?')");page.get_by_text('Your outstanding loan balance is',exact=False).last.wait_for()
                page.wait_for_function('!document.getElementById("send").disabled')
                assert page.evaluate("window.__spoken.at(-1).voice === 'Local Natural' && window.__spoken.at(-1).text.includes('75000 rupees')")
                page.evaluate("window.__utter('And the date?')");page.get_by_text('Your next instalment is',exact=False).last.wait_for()
                page.wait_for_function('!document.getElementById("send").disabled')
                assert page.evaluate("performance.getEntriesByName('servicing.voice.setup').length === 1 && performance.getEntriesByName('servicing.voice.final-to-verified').length === 2")
                assert page.evaluate("performance.getEntriesByName('servicing.voice.local-speech-start').length === 2 && performance.getEntriesByName('servicing.voice.final-to-speech-start').map(e=>e.detail.turn).join(',') === '1,2'")
                page.evaluate("window.__utter('Connect me with a real human?')");page.get_by_text('support@example.com',exact=True).last.wait_for()
                page.wait_for_function('!document.getElementById("send").disabled')
                assert page.evaluate("window.__spoken.at(-1).text.includes('support at example dot com') && window.__spoken.at(-1).voice === 'Local Natural'")
                page.evaluate("window.__utter('Pay ₹2,000.')");page.get_by_role('button',name='Confirm action').wait_for()
                page.wait_for_function('!document.getElementById("send").disabled')
                page.evaluate("window.__utter('Yes, go ahead.')");page.get_by_text('If you see a pending proposal',exact=False).last.wait_for()
                page.wait_for_function('!document.getElementById("send").disabled')
                assert '75,000.00' in page.locator('#loanBalance').inner_text()
                assert page.evaluate('window.__recognitionAttempts')==1
                page.locator('#mic').click();assert page.locator('#prompt').is_visible()
                page.evaluate("window.__utter('Pay 1000')");assert page.locator('#prompt').is_visible()
                page.locator('#newChat').click();page.wait_for_function('!document.getElementById("send").disabled')
                def chat(message,expect):
                    page.locator('#prompt').fill(message);page.locator('#send').click();page.get_by_text(expect,exact=False).first.wait_for();page.wait_for_function('!document.getElementById("send").disabled')
                page.evaluate('''() => {
                    window.__pendingSeen = false; window.__partialSeen = false;
                    const observer = new MutationObserver(() => {
                        const bubble = document.querySelector('#messages .bubble:last-child');
                        if (!bubble || bubble.classList.contains('user')) return;
                        if (bubble.querySelector('.typing-dots')) window.__pendingSeen = true;
                        const text = bubble.textContent.replace(/^Assistant/, '').trim();
                        if (text && 'Your outstanding loan balance is'.startsWith(text) && text.length < 32) window.__partialSeen = true;
                    });
                    observer.observe(document.querySelector('#messages'), {subtree:true,childList:true,characterData:true});
                }''')
                chat('What is my loan balance and when is my next EMI?','Your outstanding loan balance is');assert 'Your next instalment is' in page.locator('#messages .bubble:last-child').inner_text();assert page.evaluate('window.__pendingSeen && window.__partialSeen')
                chat('Show my loan balance and card status','Your outstanding loan balance is');assert 'card' in page.locator('#messages .bubble:last-child').inner_text().lower()
                chat('Show my balance and lock my card','Please ask financial actions separately');assert page.get_by_role('button',name='Confirm action').count()==0
                chat('Pay ₹2,000.','Record a payment of');page.get_by_role('button',name='Confirm action').click();page.get_by_text('Payment of',exact=False).first.wait_for();page.wait_for_function('!document.getElementById("send").disabled');assert '73,000.00' in page.locator('#loanBalance').inner_text()
                page.locator('#cardTab').click();chat('Lock my card','Lock credit card');page.get_by_role('button',name='Confirm action').click();page.get_by_text('is now locked',exact=False).first.wait_for();page.wait_for_function('!document.getElementById("send").disabled');assert 'Locked' in page.locator('#cardStatus').inner_text()
                chat('Request card statement','Request a card statement');page.get_by_role('button',name='Cancel',exact=True).click();page.get_by_text('Action cancelled.',exact=False).wait_for();page.wait_for_function('!document.getElementById("send").disabled')
                page.locator('#logout').click();page.get_by_role('button',name='Open workspace').wait_for();page.locator('#profile').fill('CUST-1002');page.locator('#pin').fill('1357');page.get_by_role('button',name='Open workspace').click();page.get_by_text('Welcome, Meera.').wait_for();page.wait_for_function('document.getElementById("loanBalance").innerText.includes("96,000")');assert not errors,errors
                page.set_viewport_size({'width':390,'height':844});assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                admin = browser.new_page(http_credentials={'username':'operator','password':OPERATOR_PASSWORD})
                admin.on('pageerror', lambda e: errors.append(str(e)))
                verify_message_editor(admin, url)
                assert not errors, errors
                browser.close()
                print('PASS: browser privacy notice, mic/X, synthetic continuous transcript, spoken confirmation guard, stable tabs, login, compound chat, pending/progressive response, action guard, confirmation, balance refresh, card lock, cancellation, session switch, responsive layout, independent service-message saving and validation; no uncaught JS exceptions.')
        finally:
            p.terminate();p.wait(timeout=10)
if __name__=='__main__': main()
