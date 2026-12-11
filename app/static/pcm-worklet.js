/* Downsample mono microphone frames to 16kHz PCM16LE, 100ms packets.
   Averaging the input interval reduces aliasing; no microphone audio is stored. */
class PCMInput extends AudioWorkletProcessor {
    constructor() {
        super();
        this.acc = 0;
        this.count = 0;
        this.phase = 0;
        this.buffer = new Int16Array(1600);
        this.pos = 0;
    }
    process(inputs) {
        const x = inputs[0]?.[0];
        if (!x)
            return true;
        for (const sample of x) {
            this.acc += sample;
            this.count++;
            this.phase += 16000;
            if (this.phase >= sampleRate) {
                this.phase -= sampleRate;
                const value = Math.max(-1, Math.min(1, this.acc / this.count));
                this.buffer[this.pos++] = Math.round(value * 32767);
                this.acc = 0;
                this.count = 0;
                if (this.pos === 1600) {
                    const bytes = new ArrayBuffer(3200), view = new DataView(bytes);
                    for (let i = 0; i < 1600; i++)
                        view.setInt16(i * 2, this.buffer[i], true);
                    this.port.postMessage(bytes, [bytes]);
                    this.pos = 0;
                }
            }
        }
        return true;
    }
}
registerProcessor('pcm-input', PCMInput);
