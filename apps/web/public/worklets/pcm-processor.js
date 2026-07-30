// AudioWorklet Processor：重采样到 16kHz、int16、单声道，按 20-40ms 一块输出（§7.2）
/* global sampleRate, AudioWorkletProcessor, registerProcessor */

class PcmProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.targetRate = 16000;
    this.chunkFrames = 640; // 40ms @16kHz
    this.buffer = new Int16Array(this.chunkFrames);
    this.filled = 0;
    this.ratio = sampleRate / this.targetRate;
    this.position = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const channel = input[0]; // 单声道（采集约束 channelCount:1）
    for (let i = 0; i < channel.length; i++) {
      this.position += 1;
      if (this.position >= this.ratio) {
        this.position -= this.ratio;
        const s = Math.max(-1, Math.min(1, channel[i]));
        this.buffer[this.filled++] = s < 0 ? s * 0x8000 : s * 0x7fff;
        if (this.filled >= this.chunkFrames) {
          this.port.postMessage(this.buffer.buffer.slice(0), [this.buffer.buffer.slice(0)]);
          this.filled = 0;
        }
      }
    }
    return true;
  }
}

registerProcessor("pcm-processor", PcmProcessor);
