// AudioWorklet processor — captures raw PCM Float32 frames from microphone
// and posts them to the main thread for WebSocket streaming.

class PCMCaptureProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super()
    this.bufferSize = options.processorOptions?.bufferSize || 4096
    this.buffer = new Float32Array(this.bufferSize)
    this.offset = 0
  }

  process(inputs) {
    const input = inputs[0]
    if (!input || !input[0]) return true

    const channel = input[0] // mono channel 0
    for (let i = 0; i < channel.length; i++) {
      this.buffer[this.offset++] = channel[i]

      if (this.offset >= this.bufferSize) {
        // buffer full — send to main thread
        this.port.postMessage(this.buffer.slice(0))
        this.offset = 0
      }
    }
    return true
  }
}

registerProcessor('pcm-capture', PCMCaptureProcessor)
