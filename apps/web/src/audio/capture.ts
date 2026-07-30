// 麦克风采集：getUserMedia + AudioWorklet（§7.2）
// 约束：HTTPS 上下文、用户主动授权、16kHz int16 单声道 PCM 输出

export type PcmCallback = (chunk: ArrayBuffer) => void;

export class MicCapture {
  private context: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private source: MediaStreamAudioSourceNode | null = null;

  get active(): boolean {
    return this.context !== null && this.context.state === "running";
  }

  async start(onPcm: PcmCallback): Promise<void> {
    if (this.active) return;
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: false,
      },
    });
    this.context = new AudioContext(); // 采样率由 worklet 重采样到 16kHz
    await this.context.audioWorklet.addModule("/worklets/pcm-processor.js");
    this.source = this.context.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.context, "pcm-processor");
    this.node.port.onmessage = (event: MessageEvent<ArrayBuffer>) => onPcm(event.data);
    this.source.connect(this.node);
    this.node.connect(this.context.destination);
  }

  async stop(): Promise<void> {
    this.node?.disconnect();
    this.source?.disconnect();
    this.stream?.getTracks().forEach((track) => track.stop());
    if (this.context && this.context.state !== "closed") await this.context.close();
    this.node = null;
    this.source = null;
    this.stream = null;
    this.context = null;
  }
}
