'use strict';
const $ = id => document.getElementById(id);
const set = (id, v) => {
    $(id).textContent = v;
};
const money = n => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(n / 100);
let hostedAudio = false, streamingAudio = false, activeAudio = null, audioURL = null;
let voiceMode = false, voiceTimer = null, restartTimer = null;
let liveSocket = null, liveStream = null, liveNode = null, liveSource = null, liveMuted = null, liveStarting = false, liveQueued = null, workletLoaded = false, liveGeneration = 0;
let audioContext = null, playbackAbort = null, playbackGeneration = 0, scheduledSources = new Set();
let conversationId = null;
let workflow = 'loan', busy = false, socket = null, waiting = null, recognition = null, voiceEnd = null, epoch = 0;
const samples = { loan: ['What is my loan balance?', 'When is my next EMI?', 'Show repayment schedule', 'Pay next EMI', 'Request loan statement', 'What is the foreclosure policy?', 'What hardship assistance is available?'], card: ['What is my available credit?', 'What is my card status?', 'Lock my card', 'Unlock my card', 'Request card statement', 'What happens if my card is stolen?'] };
async function api(path, data) {
    const res = await fetch('/api/' + path, data === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });
    if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw Error(typeof body.detail === 'string' ? body.detail : `Request failed (${res.status})`);
    }
    return res.json();
}
function addBubble(text, user = false, channel = 'text') {
    const b = document.createElement('div');
    b.className = 'bubble' + (user ? ' user' : '');
    const meta = document.createElement('span');
    meta.className = 'meta';
    meta.textContent = user ? (channel === 'voice' ? 'You · voice' : 'You') : 'Assistant';
    b.append(meta, document.createTextNode(text));
    $('messages').append(b);
    $('messages').scrollTop = $('messages').scrollHeight;
    return b;
}
function selectWorkflow(w) {
    workflow = w;
    for (const k of ['loan', 'card']) {
        $(k + 'Tab').classList.toggle('selected', w === k);
        $(k + 'Tab').setAttribute('aria-pressed', String(w === k));
    }
    $('examples').replaceChildren(...samples[w].map(s => {
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = s;
        b.onclick = () => {
            if (!busy && !voiceMode) {
                $('prompt').value = s;
                $('prompt').focus();
            }
        };
        return b;
    }));
    $('prompt').placeholder = w === 'loan' ? 'Ask about your next EMI…' : 'Ask about your credit card…';
}
function closeSocket() {
    if (waiting) {
        waiting.reject(Error('Connection closed'));
        waiting = null;
    }
    if (socket) {
        socket.close();
        socket = null;
    }
}
function openSocket() {
    closeSocket();
    const s = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/conversation`);
    socket = s;
    s.onclose = () => {
        if (socket !== s)
            return;
        if (waiting) {
            waiting.reject(Error('Socket closed'));
            waiting = null;
        }
        socket = null;
    };
    s.onmessage = e => {
        if (socket !== s)
            return;
        let m;
        try {
            m = JSON.parse(e.data);
        }
        catch {
            return;
        }
        if (!waiting)
            return;
        if (m.type === 'result' && m.request_id === waiting.id) {
            waiting.resolve(m.result);
            waiting = null;
        }
        else if (m.type === 'error') {
            waiting.reject(Object.assign(Error(m.message), { serverRejected: true }));
            waiting = null;
        }
    };
}
async function conversational(body) {
    if (!socket || socket.readyState !== WebSocket.OPEN)
        return api('chat', body);
    try {
        return await new Promise((resolve, reject) => {
            const timer = setTimeout(() => {
                waiting = null;
                reject(Error('Socket timeout'));
            }, 45000);
            waiting = { id: body.request_id, resolve: v => {
                    clearTimeout(timer);
                    resolve(v);
                }, reject: e => {
                    clearTimeout(timer);
                    reject(e);
                } };
            socket.send(JSON.stringify(body));
        });
    }
    catch (error) {
        if (error.serverRejected) throw error;
        closeSocket();
        return api('chat', body);
    }
}
async function overview() {
    const e = epoch, o = await api('overview');
    if (e !== epoch)
        return;
    set('loanBalance', money(o.loan.balance));
    set('loanId', o.loan.id);
    set('nextDue', o.loan.next_due ? money(o.loan.next_due.amount - o.loan.next_due.paid) : 'Paid off');
    set('dueDate', o.loan.next_due?.due_date || 'No remaining instalments');
    set('cardBalance', money(o.card.balance));
    set('cardStatus', `${o.card.id} · ${o.card.locked ? 'Locked' : 'Active'}`);
}
async function historyList() {
    const e = epoch;
    try {
        const data = await api('conversations');
        if (e !== epoch) return;
        const list = $('chatHistory');
        list.replaceChildren(...data.conversations.map(item => {
            const button = document.createElement('button');
            button.className = 'history-item' + (item.id === conversationId ? ' selected' : '');
            button.type = 'button';
            const title = document.createElement('strong');
            title.textContent = item.title;
            const date = document.createElement('small');
            date.textContent = new Date(item.updated * 1000).toLocaleString();
            button.append(title, date);
            button.onclick = () => openConversation(item.id);
            return button;
        }));
        if (!data.conversations.length) list.textContent = 'No saved conversations yet.';
    } catch (err) {
        if (e === epoch) set('chatHistory', err.message);
    }
}
function welcomeChat() {
    $('messages').replaceChildren();
    addBubble('Hello! I can help with your loan or credit card. Ask me a question or start a voice conversation. You’ll always review financial actions before they are confirmed.');
}
async function openConversation(id) {
    if (busy) return;
    const e = epoch;
    stopPlayback();
    stopLive();
    setBusy(true);
    try {
        const data = await api('conversations/' + encodeURIComponent(id));
        if (e !== epoch) return;
        conversationId = id;
        $('messages').replaceChildren();
        if (!data.turns.length) welcomeChat();
        else {
            addBubble('Earlier conversation · previous account information may have changed.');
            for (const turn of data.turns) {
                addBubble(turn.question, true);
                addBubble(turn.text);
            }
        }
        await historyList();
    } catch (err) {
        if (e === epoch) addBubble(err.message);
    } finally { if (e === epoch) setBusy(false); }
}
function newConversation() {
    if (busy) return;
    stopPlayback();
    stopLive();
    conversationId = null;
    welcomeChat();
    historyList();
}
function say(text) {
    if (!voiceMode || !('speechSynthesis' in window))
        return;
    const voices = window.speechSynthesis.getVoices().filter(x => x.localService && x.lang.startsWith('en'));
    const v = voices.find(x => /natural|enhanced|premium/i.test(x.name)) || voices.find(x => x.lang === 'en-IN') || voices[0];
    if (!v) {
        set('voiceState', 'No local speech voice available; secure text remains on screen.');
        return false;
    }
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.voice = v;
    u.lang = v.lang;
    u.rate = .96;
    u.pitch = 1;
    window.speechSynthesis.speak(u);
    return true;
}
function pendingBubble() {
    const b = addBubble('');
    b.classList.add('pending');
    const dots = document.createElement('span');
    dots.className = 'typing-dots';
    dots.setAttribute('role', 'status');
    dots.setAttribute('aria-label', 'Preparing your response');
    for (let i = 0; i < 3; i++) {
        const dot = document.createElement('span');
        dot.setAttribute('aria-hidden', 'true');
        dots.append(dot);
    }
    b.append(dots);
    return b;
}
async function revealVerified(b, text, expectedEpoch) {
    b.classList.remove('pending');
    b.querySelector('.typing-dots')?.remove();
    const content = b.lastChild;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches || document.hidden) {
        content.textContent = text;
        return;
    }
    // Reveal only a completed, guarded response. No speculative model tokens.
    const pieces = text.match(/\S+\s*|\s+/gu) || [];
    const start = performance.now();
    const duration = Math.min(650, Math.max(120, pieces.length * 12));
    let shown = 0;
    await new Promise(resolve => {
        let complete = false;
        const timeout = setTimeout(() => {
            complete = true;
            if (expectedEpoch === epoch && b.isConnected) content.textContent = text;
            resolve();
        }, duration + 100);
        function finish() { complete = true; clearTimeout(timeout); resolve(); }
        function frame(now) {
            if (complete) return;
            if (expectedEpoch !== epoch || !b.isConnected) return finish();
            const count = Math.min(pieces.length, Math.max(1, Math.ceil((now - start) / duration * pieces.length)));
            if (count > shown) {
                content.textContent += pieces.slice(shown, count).join('');
                shown = count;
                $('messages').scrollTop = $('messages').scrollHeight;
            }
            if (shown >= pieces.length || document.hidden) {
                content.textContent = text;
                return finish();
            }
            requestAnimationFrame(frame);
        }
        frame(start);
    });
}
async function showResult(r, rt, voiceTime, rid, pending = null, speechGeneration = playbackGeneration) {
    const e = epoch;
    const b = pending || addBubble(r.text);
    if (pending) await revealVerified(b, r.text, e);
    if (e !== epoch || !b.isConnected) return;
    if (r.citations?.length) {
        const refs = document.createElement('div');
        refs.className = 'actions';
        for (const c of r.citations) {
            const a = document.createElement('a');
            if (r.policy_version) a.href = `/api/policy/${encodeURIComponent(c.document)}?version=${encodeURIComponent(r.policy_version)}#page=${c.page}`;
            a.target = '_blank';
            a.rel = 'noopener';
            a.textContent = `${c.document} · source ${c.page}`;
            refs.append(a);
        }
        b.append(refs);
    }
    if (r.support_contacts?.length) {
        const links = document.createElement('div'); links.className = 'actions';
        for (const contact of r.support_contacts) {
            const mail = document.createElement('a');
            mail.href = `mailto:${contact.email}`;
            mail.textContent = contact.email;
            mail.title = `${contact.role} · ${contact.document}, source ${contact.page}`;
            links.append(mail);
        }
        b.append(links);
    }
    const schedule = r.data?.schedule || r.data?.['loan.schedule']?.schedule;
    if (schedule) {
        const table = document.createElement('table');
        table.className = 'schedule';
        const head = table.createTHead().insertRow();
        for (const k of ['Due date', 'Scheduled', 'Remaining']) {
            const th = document.createElement('th');
            th.textContent = k;
            head.append(th);
        }
        const tbody = table.createTBody();
        for (const x of schedule) {
            const row = tbody.insertRow();
            for (const v of [x.due_date, money(x.amount), money(x.amount - x.paid)])
                row.insertCell().textContent = v;
        }
        b.append(table);
    }
    if (r.proposal) {
        const box = document.createElement('div');
        box.className = 'actions';
        for (const d of ['confirm', 'cancel']) {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = d === 'confirm' ? 'primary' : 'ghost';
            btn.textContent = d === 'confirm' ? 'Confirm action' : 'Cancel';
            btn.onclick = async () => {
                if (busy)
                    return;
                stopPlayback();
                for (const el of box.children)
                    el.disabled = true;
                const e = epoch;
                setBusy(true);
                const t = performance.now();
                try {
                    const result = await api('decision', { request_id: crypto.randomUUID(), proposal_id: r.proposal.id, decision: d, conversation_id: conversationId });
                    if (e !== epoch)
                        return;
                    await showResult(result, performance.now() - t, null);
                    await Promise.all([overview(), historyList()]);
                    box.replaceChildren(document.createTextNode(result.status.replaceAll('_', ' ')));
                }
                catch (err) {
                    if (e === epoch) {
                        addBubble(err.message);
                        for (const el of box.children)
                            el.disabled = false;
                    }
                }
                finally {
                    if (e === epoch) {
                        setBusy(false);
                        drainVoiceQueue();
                    }
                }
            };
            box.append(btn);
        }
        b.append(box);
    }
    if (voiceMode && speechGeneration === playbackGeneration && !liveQueued) {
        if (hostedAudio && rid && r.voice_visibility === 'public_policy')
            speakHosted(rid, r.text);
        else if (!say(r.text) && hostedAudio && rid)
            speakHosted(rid, 'Your secure servicing response is available on screen.');
    }
    if (r.workflow && ['loan', 'card'].includes(r.workflow) && !Object.keys(r.data || {}).some(key => key.includes('.'))) selectWorkflow(r.workflow);
    if (voiceMode && r.proposal) set('voiceState', 'Review the action on screen. Tap Confirm action or Cancel.');
    $('messages').scrollTop = $('messages').scrollHeight;
}
function setBusy(v) {
    busy = v;
    $('send').disabled = v;
    $('newChat').disabled = v;
    $('mic').disabled = !voiceMode && (v || (!SpeechRecognitionClass && !streamingAudio));
    $('loanTab').disabled = v || voiceMode;
    $('cardTab').disabled = v || voiceMode;
}
async function send(text, channel = 'text') {
    if (busy || !text.trim() || (channel === 'text' && voiceMode) || (channel === 'voice' && !voiceMode))
        return;
    if (text.trim().length > 1000) {
        addBubble('Your message is too long. Please ask a shorter question.');
        return;
    }
    stopPlayback();
    const speechGeneration = playbackGeneration;
    if (voiceMode) {
        unlockAudio();
        set('voiceState', 'Preparing your reply…');
        set('interimText', '');
    }
    const e = epoch, voiceTime = channel === 'voice' ? voiceEnd : null;
    voiceEnd = null;
    setBusy(true);
    $('prompt').value = '';
    addBubble(text, true, channel);
    const pending = pendingBubble();
    const start = performance.now();
    try {
        if (!conversationId) {
            const created = await api('conversations', {});
            if (e !== epoch) return;
            conversationId = created.id;
        }
        const rid = crypto.randomUUID();
        const r = await conversational({ request_id: rid, text: text.trim(), workflow, channel, conversation_id: conversationId });
        if (e !== epoch)
            return;
        const now = performance.now();
        await showResult(r, now - start, voiceTime === null ? null : now - voiceTime, rid, pending, speechGeneration);
        if (e !== epoch) return;
        await Promise.all([overview(), historyList()]);
    }
    catch (err) {
        if (e === epoch) {
            if (pending.classList.contains('pending')) pending.remove();
            addBubble(err.message);
        }
    }
    finally {
        if (e === epoch) {
            setBusy(false);
            drainVoiceQueue();
        }
    }
}
async function workspace(user) {
    epoch++;
    $('login').classList.add('hidden');
    $('workspace').classList.remove('hidden');
    $('logout').classList.remove('hidden');
    set('greeting', `Welcome, ${user.name.split(' ')[0]}.`);
    set('customer', user.customer_id + ' · Retail customer');
    conversationId = null;
    setBusy(false);
    selectWorkflow('loan');
    welcomeChat();
    openSocket();
    await Promise.all([overview(), historyList()]);
}
$('loginForm').onsubmit = async (e) => {
    e.preventDefault();
    set('loginError', '');
    try {
        await workspace(await api('login', { customer_id: $('profile').value, pin: $('pin').value }));
        $('pin').value = '';
    }
    catch (err) {
        set('loginError', err.message);
    }
};
$('logout').onclick = async () => {
    epoch++;
    stopLive();
    stopPlayback();
    closeSocket();
    activeAudio?.pause();
    if ('speechSynthesis' in window)
        window.speechSynthesis.cancel();
    try {
        await api('logout', {});
    }
    catch (err) {
        addBubble(err.message);
        return;
    }
    $('workspace').classList.add('hidden');
    $('logout').classList.add('hidden');
    $('login').classList.remove('hidden');
    $('messages').replaceChildren();
    $('chatHistory').replaceChildren();
    conversationId = null;
    setBusy(false);
};
$('loanTab').onclick = () => selectWorkflow('loan');
$('cardTab').onclick = () => selectWorkflow('card');
$('newChat').onclick = newConversation;
$('chatForm').onsubmit = e => {
    e.preventDefault();
    send($('prompt').value);
};
const SpeechRecognitionClass = window.SpeechRecognition || window.webkitSpeechRecognition;
$('mic').onclick = () => {
    if (voiceMode) { stopLive(); return; }
    if (busy) return;
    startVoice();
};
(async () => {
    try {
        const h = await api('health');
        hostedAudio = h.audio_provider;
        streamingAudio = h.streaming_audio;
        set('health', 'Service available');
        setBusy(busy);
    } catch { set('health', 'Service unavailable'); }
    try { await workspace(await api('me')); } catch { /* signed out */ }
})();
function unlockAudio() {
    try {
        if (!audioContext)
            audioContext = new AudioContext();
        if (audioContext.state === 'suspended')
            audioContext.resume().catch(() => {
            });
    }
    catch { /* fallback */
    }
}
function stopPlayback() {
    playbackGeneration++;
    playbackAbort?.abort();
    playbackAbort = null;
    for (const node of scheduledSources) {
        try {
            node.stop();
        }
        catch { /* ended */
        }
    }
    scheduledSources.clear();
    activeAudio?.pause();
    if (audioURL) {
        URL.revokeObjectURL(audioURL);
        audioURL = null;
    }
    window.speechSynthesis?.cancel();
}
async function speakHosted(rid, text) {
    stopPlayback();
    const generation = playbackGeneration, e = epoch;
    unlockAudio();
    if (streamingAudio && audioContext && audioContext.state === 'running') {
        const controller = new AbortController();
        playbackAbort = controller;
        const t = performance.now();
        let first = false, tail = null, at = audioContext.currentTime + .06;
        try {
            const res = await fetch('/api/voice/stream/' + rid, { signal: controller.signal });
            if (!res.ok || !res.body)
                throw Error('Streaming unavailable');
            const reader = res.body.getReader();
            while (true) {
                const { done, value } = await reader.read();
                if (done)
                    break;
                if (generation !== playbackGeneration || e !== epoch) {
                    await reader.cancel();
                    return;
                }
                const bytes = tail === null ? value : Uint8Array.from([tail, ...value]);
                const length = bytes.length - (bytes.length % 2);
                tail = length < bytes.length ? bytes[length] : null;
                if (!length)
                    continue;
                const buffer = audioContext.createBuffer(1, length / 2, 24000), data = buffer.getChannelData(0), view = new DataView(bytes.buffer, bytes.byteOffset, length);
                for (let i = 0; i < data.length; i++)
                    data[i] = view.getInt16(i * 2, true) / 32768;
                const node = audioContext.createBufferSource();
                node.buffer = buffer;
                node.connect(audioContext.destination);
                scheduledSources.add(node);
                node.onended = () => scheduledSources.delete(node);
                at = Math.max(at, audioContext.currentTime + .025);
                node.start(at);
                at += buffer.duration;
                if (!first) {
                    first = true;

                }
            }
            if (!first)
                throw Error('Empty audio stream');
            return;
        }
        catch (err) {
            if (controller.signal.aborted || e !== epoch || generation !== playbackGeneration)
                return;
            if (first) {
                set('voiceState', 'Audio stream interrupted. Text response remains available.');
                return;
            }
            set('voiceState', 'Streaming unavailable · recorded playback fallback');
        }
    }
    if (generation === playbackGeneration && e === epoch)
        await speakRecorded(rid, text, generation);
}
async function speakRecorded(rid, text, generation) {
    const e = epoch;
    try {
        activeAudio?.pause();
        if (audioURL)
            URL.revokeObjectURL(audioURL);
        const t = performance.now();
        const controller = new AbortController();
        playbackAbort = controller;
        const res = await fetch('/api/voice/speech/' + rid, { signal: controller.signal });
        if (!res.ok)
            throw Error('Speech provider unavailable');
        const blob = await res.blob();
        if (e !== epoch || generation !== playbackGeneration)
            return;
        audioURL = URL.createObjectURL(blob);
        activeAudio = new Audio(audioURL);
        await activeAudio.play();

    }
    catch (err) {
        if (e === epoch && generation === playbackGeneration && err.name !== 'AbortError') {
            set('voiceState', err.message + ' · browser playback fallback');
            say(text);
        }
    }
}
// Voice mode is an exclusive composer state. The server remains the only
// authority for financial proposals, and only the on-screen decision control
// calls the decision endpoint. Voice transcripts never invoke that endpoint.
const MIC_ICON = $('mic').innerHTML;
const CLOSE_ICON = '<svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg>';
function voiceNotice(text) {
    set('voiceNotice', text);
    $('voiceNotice').classList.toggle('hidden', !text);
}
function voiceUI(active) {
    voiceMode = active;
    $('chatForm').classList.toggle('voice-active', active);
    $('prompt').disabled = active;
    $('prompt').classList.toggle('hidden', active);
    $('send').classList.toggle('hidden', active);
    $('voiceTranscript').classList.toggle('hidden', !active);
    $('examples').classList.toggle('voice-inactive', active);
    $('mic').innerHTML = active ? CLOSE_ICON : MIC_ICON;
    $('mic').setAttribute('aria-label', active ? 'End voice conversation' : 'Start voice conversation');
    $('mic').title = active ? 'End voice conversation' : 'Start voice conversation';
    set('interimText', '');
    setBusy(busy);
}
function stopLive(message = '') {
    liveGeneration++;
    clearTimeout(voiceTimer); clearTimeout(restartTimer);
    liveQueued = null; liveStarting = false;
    voiceUI(false);
    const r = recognition; recognition = null;
    try { r?.abort(); } catch { /* already ended */ }
    const s = liveSocket; liveSocket = null;
    if (s) s.close();
    try { liveNode?.disconnect(); liveSource?.disconnect(); liveMuted?.disconnect(); } catch { /* already disconnected */ }
    liveStream?.getTracks().forEach(t => t.stop());
    liveNode = liveSource = liveMuted = liveStream = null;
    stopPlayback();
    voiceNotice(message);
}
function drainVoiceQueue() {
    if (!voiceMode || busy) return;
    if (liveQueued) {
        const next = liveQueued; liveQueued = null;
        send(next, 'voice');
    } else if (!$('voiceState').textContent.startsWith('Review the action')) {
        set('voiceState', 'Listening… speak naturally');
    }
}
function interimVoice(text) {
    if (!voiceMode || !text.trim()) return;
    if (text.trim().length >= 3) stopPlayback();
    set('voiceState', 'Listening…');
    set('interimText', text);
}
function finalVoice(text) {
    if (!voiceMode || !text.trim()) return;
    stopPlayback();
    set('interimText', text);
    voiceEnd = performance.now();
    if (text.trim().length > 1000) {
        set('voiceState', 'That was too long. Please ask a shorter question.');
        return;
    }
    if (busy) {
        if (liveQueued) { set('voiceState', 'One question is queued. Please repeat after the reply.'); return; }
        liveQueued = text;
        set('voiceState', 'Next question queued…');
    } else send(text, 'voice');
}
function startBrowserVoice(g) {
    if (!SpeechRecognitionClass) throw Error('Voice is unavailable in this browser. You can still type.');
    const r = new SpeechRecognitionClass(); recognition = r;
    r.lang = 'en-IN'; r.interimResults = true; r.continuous = true;
    r.onstart = () => { if (g === liveGeneration && voiceMode) set('voiceState', 'Listening… speak naturally'); };
    r.onspeechstart = () => { if (g === liveGeneration && voiceMode) stopPlayback(); };
    r.onresult = event => {
        if (g !== liveGeneration || !voiceMode) return;
        let interim = '', final = '';
        for (let i = event.resultIndex; i < event.results.length; i++) {
            const text = event.results[i][0].transcript;
            if (event.results[i].isFinal) final += ' ' + text; else interim += ' ' + text;
        }
        if (interim.trim()) interimVoice(interim.trim());
        if (final.trim()) finalVoice(final.trim());
    };
    r.onerror = event => {
        if (g !== liveGeneration || !voiceMode) return;
        if (event.error === 'no-speech') return;
        stopLive('Voice unavailable. Check microphone permissions and try again.');
    };
    r.onend = () => {
        if (g !== liveGeneration || !voiceMode) return;
        restartTimer = setTimeout(() => {
            if (g !== liveGeneration || !voiceMode) return;
            try { r.start(); } catch { stopLive('Voice ended. Tap the microphone to try again.'); }
        }, 300);
    };
    r.start();
}
async function startVoice() {
    if (voiceMode || busy) return;
    voiceNotice(''); voiceUI(true); set('voiceState', 'Connecting voice…');
    const e = epoch, g = ++liveGeneration;
    liveStarting = true; stopPlayback(); unlockAudio();
    // Match the bounded hosted STT session. No uncontrolled reconnection loop.
    voiceTimer = setTimeout(() => { if (g === liveGeneration) stopLive('Voice session ended. Tap the microphone to start another conversation.'); }, 178000);
    try {
        if (!streamingAudio) { startBrowserVoice(g); return; }
        if (!audioContext?.audioWorklet) throw Error('Voice requires a secure browser audio context.');
        await audioContext.resume();
        if (!workletLoaded) {
            await audioContext.audioWorklet.addModule('/static/pcm-worklet.js');
            workletLoaded = true;
        }
        if (e !== epoch || g !== liveGeneration || !voiceMode) return;
        // The visible notice and deliberate mic click constitute the demo opt-in;
        // the browser still owns its native microphone permission prompt.
        const stream = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
        if (e !== epoch || g !== liveGeneration || !voiceMode) { stream.getTracks().forEach(t => t.stop()); return; }
        liveStream = stream;
        const s = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/live-transcription?synthetic_audio_consent=true`);
        liveSocket = s;
        s.onmessage = event => {
            if (s !== liveSocket || g !== liveGeneration || !voiceMode) return;
            let m; try { m=JSON.parse(event.data); } catch { stopLive('Voice returned an invalid event. Please try again.'); return; }
            if (m.type === 'ready' && !liveNode) {
                try {
                    liveSource = audioContext.createMediaStreamSource(stream);
                    liveNode = new AudioWorkletNode(audioContext, 'pcm-input');
                    liveMuted = audioContext.createGain(); liveMuted.gain.value = 0;
                    liveSource.connect(liveNode).connect(liveMuted).connect(audioContext.destination);
                    liveNode.port.onmessage = packet => {
                        if (s !== liveSocket || s.readyState !== WebSocket.OPEN) return;
                        if (s.bufferedAmount > 65536) { stopLive('Voice connection is too slow. Please try again.'); return; }
                        s.send(packet.data);
                    };
                    set('voiceState', 'Listening… speak naturally');
                } catch { stopLive('Microphone processing failed. Try voice again or type.'); }
            } else if (m.type === 'interim' && typeof m.text === 'string') interimVoice(m.text);
            else if (m.type === 'final' && typeof m.text === 'string') finalVoice(m.text);
            else if (m.type === 'error') stopLive(m.message || 'Voice unavailable. Please try again.');
        };
        s.onclose = () => { if (s === liveSocket) stopLive('Voice connection closed. Tap the microphone to start again.'); };
        s.onerror = () => { if (s === liveSocket) stopLive('Voice connection unavailable. Please try again.'); };
    } catch (err) { if (g === liveGeneration) stopLive(err.message || 'Voice could not start.'); }
    finally { if (g === liveGeneration) liveStarting = false; }
}
