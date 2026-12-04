import { useState, useRef, useCallback, useEffect } from 'react'

const STATES = {
  IDLE: 'idle',
  CONNECTING: 'connecting',
  LISTENING: 'listening',
  THINKING: 'thinking',
  SPEAKING: 'speaking',
  HOLD: 'hold',
}

const IVR_LABELS = {
  0: 'main menu',
  1: 'account services',
  2: 'recharge',
  3: 'ai support',
  4: 'balance inquiry',
  5: 'plan details',
}

const DTMF_FREQS = {
  '1': [697, 1209], '2': [697, 1336], '3': [697, 1477],
  '4': [770, 1209], '5': [770, 1336], '6': [770, 1477],
  '7': [852, 1209], '8': [852, 1336], '9': [852, 1477],
  '*': [941, 1209], '0': [941, 1336], '#': [941, 1477],
}

const DIAL_KEYS = [
  { num: '1', sub: '' },
  { num: '2', sub: 'ABC' },
  { num: '3', sub: 'DEF' },
  { num: '4', sub: 'GHI' },
  { num: '5', sub: 'JKL' },
  { num: '6', sub: 'MNO' },
  { num: '7', sub: 'PQRS' },
  { num: '8', sub: 'TUV' },
  { num: '9', sub: 'WXYZ' },
  { num: '*', sub: '' },
  { num: '0', sub: '+' },
  { num: '#', sub: '' },
]

const WS_URL = import.meta.env.VITE_WS_URL || 'ws://localhost:8000/ws/call'

function formatToolSummary(msg) {
  const r = msg.result || {}
  if (msg.name === 'get_account_balance' && r.balance_inr !== undefined) {
    return `${msg.name} → Rs ${Number(r.balance_inr).toFixed(2)}, ${r.data_remaining_gb} GB left`
  }
  if (msg.name === 'get_plan_details' && r.plan_name) {
    return `${msg.name} → ${r.plan_name} (valid ${r.validity_date})`
  }
  if (msg.name === 'apply_recharge' && r.ok) {
    return `${msg.name} → ${r.plan_name} applied (bal Rs ${Number(r.new_balance_inr).toFixed(2)})`
  }
  if (msg.name === 'create_support_ticket' && r.ok) {
    return `${msg.name} → ticket ${r.ticket_id} (${r.category})`
  }
  return `${msg.name} → ${JSON.stringify(r)}`
}

export default function App() {
  const [callState, setCallState] = useState(STATES.IDLE)
  const [elapsed, setElapsed] = useState(0)
  const [transcript, setTranscript] = useState([])
  const [isMuted, setIsMuted] = useState(false)
  const [isOnHold, setIsOnHold] = useState(false)
  const [showKeypad, setShowKeypad] = useState(true)
  const [bargeIn, setBargeIn] = useState(false)
  const [ivrLevel, setIvrLevel] = useState(0)
  const [ivrLabel, setIvrLabel] = useState('main menu')
  const [stats, setStats] = useState({ latency: '--', tokens: 0, stt: '--' })
  const [waveform, setWaveform] = useState(Array(32).fill(4))
  const [errorMsg, setErrorMsg] = useState('')

  const timerRef = useRef(null)
  const wsRef = useRef(null)
  const streamRef = useRef(null)
  const audioCtxRef = useRef(null)
  const workletRef = useRef(null)
  const analyserRef = useRef(null)
  const animRef = useRef(null)
  const playQueueRef = useRef([])
  const isPlayingRef = useRef(false)
  const currentSourceRef = useRef(null)
  const playbackCooldownRef = useRef(0)
  const pendingListeningRef = useRef(false)
  const transcriptEndRef = useRef(null)

  const callActiveRef = useRef(false)
  const callStateRef = useRef(STATES.IDLE)
  const isMutedRef = useRef(false)
  const isOnHoldRef = useRef(false)
  const bargeInRef = useRef(false)

  const updateCallState = useCallback((next) => {
    callStateRef.current = next
    setCallState(next)
  }, [])

  // ── elapsed timer ──
  useEffect(() => {
    if (callState !== STATES.IDLE && callState !== STATES.CONNECTING) {
      timerRef.current = setInterval(() => setElapsed(e => e + 1), 1000)
    } else {
      clearInterval(timerRef.current)
    }
    return () => clearInterval(timerRef.current)
  }, [callState])

  // ── auto-scroll transcript ──
  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [transcript])

  const formatTime = (s) => {
    const m = Math.floor(s / 60).toString().padStart(2, '0')
    const sec = (s % 60).toString().padStart(2, '0')
    return `${m}:${sec}`
  }

  // ── stop active TTS audio playback ──
  const stopPlayback = useCallback(() => {
    playQueueRef.current = []
    if (currentSourceRef.current) {
      try {
        currentSourceRef.current.onended = null
        currentSourceRef.current.stop()
      } catch {
        // already stopped
      }
      currentSourceRef.current = null
    }
    if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel()
    }
    isPlayingRef.current = false
    pendingListeningRef.current = false
  }, [])

  // ── waveform animation from analyser with background noise gate ──
  const animateWaveform = useCallback(() => {
    if (!analyserRef.current) {
      setWaveform(Array(32).fill(4))
      return
    }
    if (isMutedRef.current || isOnHoldRef.current || (!bargeInRef.current && isPlayingRef.current)) {
      setWaveform(Array(32).fill(4))
      animRef.current = requestAnimationFrame(animateWaveform)
      return
    }

    const data = new Uint8Array(analyserRef.current.frequencyBinCount)
    analyserRef.current.getByteFrequencyData(data)
    const step = Math.max(1, Math.floor(data.length / 32))

    let sum = 0
    for (let i = 0; i < data.length; i++) sum += data[i]
    const avgEnergy = sum / data.length

    const NOISE_FLOOR = 22
    if (avgEnergy < NOISE_FLOOR) {
      setWaveform(Array(32).fill(4))
      animRef.current = requestAnimationFrame(animateWaveform)
      return
    }

    const bars = Array.from({ length: 32 }, (_, i) => {
      const val = data[i * step] || 0
      if (val < NOISE_FLOOR) return 4
      return Math.max(4, ((val - NOISE_FLOOR) / (255 - NOISE_FLOOR)) * 64)
    })
    setWaveform(bars)
    animRef.current = requestAnimationFrame(animateWaveform)
  }, [])

  // ── play TTS audio chunk from backend ──
  const playAudioChunk = useCallback(async (base64Audio) => {
    if (isOnHoldRef.current || !callActiveRef.current) return
    playQueueRef.current.push(base64Audio)
    if (isPlayingRef.current) return

    isPlayingRef.current = true
    while (playQueueRef.current.length > 0 && callActiveRef.current && !isOnHoldRef.current) {
      const chunk = playQueueRef.current.shift()
      try {
        const binary = atob(chunk)
        const bytes = new Uint8Array(binary.length)
        for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)

        const audioCtx = audioCtxRef.current || new AudioContext()
        audioCtxRef.current = audioCtx
        if (audioCtx.state === 'suspended') {
          await audioCtx.resume()
        }
        const buffer = await audioCtx.decodeAudioData(bytes.buffer.slice(0))
        const source = audioCtx.createBufferSource()
        source.buffer = buffer
        source.connect(audioCtx.destination)
        currentSourceRef.current = source

        await new Promise((resolve) => {
          source.onended = resolve
          source.start()
        })
        currentSourceRef.current = null
      } catch (err) {
        console.warn('audio playback error:', err)
        currentSourceRef.current = null
      }
    }
    isPlayingRef.current = false
    playbackCooldownRef.current = Date.now() + 350
    if (pendingListeningRef.current && callActiveRef.current && !isOnHoldRef.current) {
      pendingListeningRef.current = false
      updateCallState(STATES.LISTENING)
    }
  }, [updateCallState])

  // ── fallback browser TTS if backend edge-tts fails ──
  const speakFallback = useCallback((text) => {
    if (!('speechSynthesis' in window) || isOnHoldRef.current || !callActiveRef.current) return
    const utter = new SpeechSynthesisUtterance(text)
    utter.rate = 1.05
    isPlayingRef.current = true
    utter.onend = () => {
      isPlayingRef.current = false
      playbackCooldownRef.current = Date.now() + 350
      if (pendingListeningRef.current && callActiveRef.current && !isOnHoldRef.current) {
        pendingListeningRef.current = false
        updateCallState(STATES.LISTENING)
      }
    }
    window.speechSynthesis.speak(utter)
  }, [updateCallState])

  // ── play authentic DTMF dual-tone beep ──
  const playDtmfTone = useCallback((key) => {
    const freqs = DTMF_FREQS[key]
    const audioCtx = audioCtxRef.current
    if (!freqs || !audioCtx || audioCtx.state === 'closed') return
    try {
      const now = audioCtx.currentTime
      const gain = audioCtx.createGain()
      gain.gain.setValueAtTime(0.06, now)
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.09)
      gain.connect(audioCtx.destination)

      freqs.forEach((f) => {
        const osc = audioCtx.createOscillator()
        osc.type = 'sine'
        osc.frequency.setValueAtTime(f, now)
        osc.connect(gain)
        osc.start(now)
        osc.stop(now + 0.09)
      })
    } catch {
      // ignore tone errors
    }
  }, [])

  // ── send JSON message to backend ──
  const sendMessage = useCallback((msg) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(msg))
    }
  }, [])

  // ── end call ──
  const endCall = useCallback(() => {
    callActiveRef.current = false
    sendMessage({ type: 'end' })
    stopPlayback()

    cancelAnimationFrame(animRef.current)
    setWaveform(Array(32).fill(4))

    if (workletRef.current) {
      workletRef.current.disconnect()
      workletRef.current = null
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(t => t.stop())
      streamRef.current = null
    }
    if (wsRef.current) {
      const ws = wsRef.current
      wsRef.current = null
      ws.onclose = null
      ws.onerror = null
      ws.close()
    }
    if (audioCtxRef.current && audioCtxRef.current.state !== 'closed') {
      audioCtxRef.current.close().catch(() => {})
      audioCtxRef.current = null
    }

    analyserRef.current = null
    isMutedRef.current = false
    isOnHoldRef.current = false
    setIsMuted(false)
    setIsOnHold(false)
    updateCallState(STATES.IDLE)
    setElapsed(0)
  }, [sendMessage, stopPlayback, updateCallState])

  // ── handle incoming WebSocket messages ──
  const handleMessage = useCallback((event) => {
    if (typeof event.data !== 'string') return

    try {
      const msg = JSON.parse(event.data)

      switch (msg.type) {
        case 'state':
          if (isOnHoldRef.current) break
          if (msg.state === STATES.LISTENING && isPlayingRef.current) {
            pendingListeningRef.current = true
            break
          }
          pendingListeningRef.current = false
          updateCallState(msg.state)
          break

        case 'interrupted':
          stopPlayback()
          updateCallState(STATES.LISTENING)
          break

        case 'transcript':
          setTranscript(t => {
            const last = t[t.length - 1]
            if (last && last.role === msg.role && !last.final) {
              return [...t.slice(0, -1), { role: msg.role, text: msg.text, final: !!msg.final, streaming: !msg.final }]
            }
            return [...t, { role: msg.role, text: msg.text, final: !!msg.final, streaming: !msg.final }]
          })
          break

        case 'tool_call':
          setTranscript(t => [
            ...t,
            { role: 'tool', text: formatToolSummary(msg), final: true },
          ])
          break

        case 'audio':
          playAudioChunk(msg.data)
          break

        case 'tts_fallback':
          speakFallback(msg.text)
          break

        case 'stats':
          setStats(s => ({
            latency: msg.latency || s.latency,
            stt: msg.stt || s.stt,
            tokens: msg.tokens ?? s.tokens,
          }))
          break

        case 'ivr':
          setIvrLevel(msg.level)
          setIvrLabel(msg.label || IVR_LABELS[msg.level] || 'main menu')
          break

        case 'error':
          console.error('server error:', msg.message)
          setErrorMsg(msg.message || 'Backend pipeline error')
          break
      }
    } catch {
      // ignore non-json
    }
  }, [playAudioChunk, speakFallback, stopPlayback, updateCallState])

  // ── start call ──
  const startCall = useCallback(async () => {
    setErrorMsg('')
    updateCallState(STATES.CONNECTING)
    setElapsed(0)
    setTranscript([])
    setStats({ latency: '--', tokens: 0, stt: '--' })
    setIvrLevel(0)
    setIvrLabel('main menu')
    isMutedRef.current = false
    isOnHoldRef.current = false
    setIsMuted(false)
    setIsOnHold(false)
    playQueueRef.current = []
    pendingListeningRef.current = false

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { sampleRate: 16000, channelCount: 1, echoCancellation: true, noiseSuppression: true },
      })
      streamRef.current = stream

      const audioCtx = new AudioContext({ sampleRate: 16000 })
      audioCtxRef.current = audioCtx
      if (audioCtx.state === 'suspended') {
        await audioCtx.resume()
      }
      const source = audioCtx.createMediaStreamSource(stream)
      const analyser = audioCtx.createAnalyser()
      analyser.fftSize = 256
      source.connect(analyser)
      analyserRef.current = analyser
      animRef.current = requestAnimationFrame(animateWaveform)

      await audioCtx.audioWorklet.addModule('/audio-processor.js')
      const worklet = new AudioWorkletNode(audioCtx, 'pcm-capture', {
        processorOptions: { bufferSize: 4096 },
      })
      source.connect(worklet)
      workletRef.current = worklet

      const ws = new WebSocket(WS_URL)
      wsRef.current = ws

      ws.onopen = () => {
        callActiveRef.current = true
        updateCallState(STATES.LISTENING)
        ws.send(JSON.stringify({ type: 'start' }))
        ws.send(JSON.stringify({ type: 'config', barge_in: bargeInRef.current }))
      }

      ws.onmessage = handleMessage

      ws.onerror = () => {
        console.error('websocket connection failed')
        setErrorMsg('Cannot connect to VoiFlow backend (ws://localhost:8000)')
        endCall()
      }

      ws.onclose = () => {
        if (callActiveRef.current) {
          setErrorMsg('Call connection closed')
          endCall()
        }
      }

      worklet.port.onmessage = (e) => {
        const canStreamEchoSafe =
          !isPlayingRef.current &&
          callStateRef.current === STATES.LISTENING &&
          Date.now() >= playbackCooldownRef.current
        const canStreamWithBargeIn = bargeInRef.current && !isOnHoldRef.current

        if (
          ws.readyState === WebSocket.OPEN &&
          callActiveRef.current &&
          !isMutedRef.current &&
          !isOnHoldRef.current &&
          (canStreamEchoSafe || canStreamWithBargeIn)
        ) {
          const float32 = e.data
          const int16 = new Int16Array(float32.length)
          for (let i = 0; i < float32.length; i++) {
            const s = Math.max(-1, Math.min(1, float32[i]))
            int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff
          }
          ws.send(int16.buffer)
        }
      }
    } catch (err) {
      console.error('failed to start call:', err)
      setErrorMsg(err?.message || 'Microphone permission or audio setup failed')
      endCall()
    }
  }, [animateWaveform, endCall, handleMessage, updateCallState])

  // ── mute toggle ──
  const toggleMute = useCallback(() => {
    setIsMuted(m => {
      const next = !m
      isMutedRef.current = next
      sendMessage({ type: 'mute', muted: next || isOnHoldRef.current })
      return next
    })
  }, [sendMessage])

  // ── hold toggle ──
  const toggleHold = useCallback(() => {
    setIsOnHold(h => {
      const next = !h
      isOnHoldRef.current = next
      if (next) {
        stopPlayback()
        sendMessage({ type: 'mute', muted: true })
        updateCallState(STATES.HOLD)
      } else {
        sendMessage({ type: 'mute', muted: isMutedRef.current })
        updateCallState(STATES.LISTENING)
      }
      return next
    })
  }, [sendMessage, stopPlayback, updateCallState])

  // ── barge-in mode toggle ──
  const toggleBargeIn = useCallback(() => {
    setBargeIn(prev => {
      const next = !prev
      bargeInRef.current = next
      sendMessage({ type: 'config', barge_in: next })
      return next
    })
  }, [sendMessage])

  // ── manual interrupt ──
  const handleInterrupt = useCallback(() => {
    if (!callActiveRef.current || isOnHoldRef.current) return
    stopPlayback()
    sendMessage({ type: 'interrupt' })
    updateCallState(STATES.LISTENING)
  }, [sendMessage, stopPlayback, updateCallState])

  // ── dialpad press ──
  const handleDial = useCallback((key) => {
    if (!callActiveRef.current || isOnHoldRef.current) return
    playDtmfTone(key)
    stopPlayback()
    sendMessage({ type: 'dtmf', key })
    setTranscript(t => [...t, { role: 'user', text: `[DTMF] ${key}`, final: true }])
  }, [playDtmfTone, sendMessage, stopPlayback])

  const isActive = callState !== STATES.IDLE
  const canInterrupt = isActive && (callState === STATES.SPEAKING || callState === STATES.THINKING)

  return (
    <div className="app">
      {/* ── header ── */}
      <header className="header">
        <div className="header-brand">
          <h1>voiflow</h1>
          <span className="header-tag">voice ai · v0.2</span>
        </div>
        <div className="header-controls">
          <button
            className={`mode-pill ${bargeIn ? 'active' : ''}`}
            onClick={toggleBargeIn}
            title="Enable mid-speech interruption (best with headphones)"
          >
            barge-in: {bargeIn ? 'on' : 'off'}
          </button>
          <span className="header-status">
            {isActive ? `session active · ${formatTime(elapsed)}` : 'no active session'}
          </span>
        </div>
      </header>

      {errorMsg && (
        <div className="error-banner">
          <span>{errorMsg}</span>
          <button className="error-dismiss" onClick={() => setErrorMsg('')}>×</button>
        </div>
      )}

      {/* ── main ── */}
      <div className="main-grid">
        {/* ── left: call panel ── */}
        <div className="panel call-panel">
          <div className="panel-header">
            <span className="panel-title">call</span>
            <span className="ivr-indicator">ivr/{ivrLabel || IVR_LABELS[ivrLevel] || 'main menu'}</span>
          </div>

          <div className="call-display">
            <span className="call-icon-text">
              {callState === STATES.IDLE ? '///' :
               callState === STATES.CONNECTING ? '...' :
               callState === STATES.HOLD ? '||' :
               callState === STATES.LISTENING ? '((•))' :
               callState === STATES.THINKING ? '{…}' : '◉))'}
            </span>
            <span className="call-label">
              {callState === STATES.IDLE ? 'ready to connect' :
               callState === STATES.CONNECTING ? 'establishing link' :
               callState === STATES.HOLD ? 'call on hold' :
               'telco ai support'}
            </span>
            {isActive && <span className="call-timer">{formatTime(elapsed)}</span>}
            {isActive && (
              <span className={`call-state ${callState}`}>
                {callState === STATES.HOLD ? 'on hold' : isMuted ? 'muted' : callState}
              </span>
            )}
            {canInterrupt && (
              <button className="interrupt-btn" onClick={handleInterrupt}>
                interrupt ai
              </button>
            )}
          </div>

          {showKeypad && (
            <div className="dialpad">
              {DIAL_KEYS.map(k => (
                <button
                  key={k.num}
                  className="dial-key"
                  onClick={() => handleDial(k.num)}
                  disabled={!isActive || isOnHold}
                >
                  {k.num}
                  {k.sub && <span className="dial-key-sub">{k.sub}</span>}
                </button>
              ))}
            </div>
          )}

          <div className="call-actions">
            <button
              className={`action-btn ${isMuted ? 'active' : ''}`}
              onClick={toggleMute}
              disabled={!isActive}
            >
              <span className="action-icon">{isMuted ? '⊘' : '⊙'}</span>
              mute
            </button>
            <button
              className={`action-btn ${isOnHold ? 'active' : ''}`}
              onClick={toggleHold}
              disabled={!isActive}
            >
              <span className="action-icon">⇌</span>
              hold
            </button>
            <button
              className={`action-btn ${showKeypad ? 'active' : ''}`}
              onClick={() => setShowKeypad(k => !k)}
            >
              <span className="action-icon">⊞</span>
              keypad
            </button>
          </div>

          <div className="call-btn-row">
            {!isActive ? (
              <button className="call-btn" onClick={startCall}>
                start call
              </button>
            ) : (
              <button className="call-btn end" onClick={endCall}>
                end call
              </button>
            )}
          </div>
        </div>

        {/* ── right column ── */}
        <div className="right-column">
          <div className="panel">
            <div className="panel-header">
              <span className="panel-title">waveform</span>
              <span className="panel-title" style={{ opacity: 0.5 }}>
                {!isActive ? 'idle' : isOnHold ? 'hold' : isMuted ? 'muted' : 'live'}
              </span>
            </div>
            <div className="waveform-container">
              {waveform.map((h, i) => (
                <div
                  key={i}
                  className={`waveform-bar ${isActive && !isMuted && !isOnHold ? 'active' : ''}`}
                  style={{ height: `${h}px` }}
                />
              ))}
            </div>
          </div>

          <div className="panel transcript-panel">
            <div className="panel-header">
              <span className="panel-title">transcript</span>
              <span className="panel-title" style={{ opacity: 0.5 }}>
                {transcript.length} entries
              </span>
            </div>
            <div className="panel-body">
              {transcript.length === 0 ? (
                <div className="transcript-empty">
                  start a call to begin transcription
                </div>
              ) : (
                <>
                  {transcript.map((entry, i) => (
                    <div key={i} className="transcript-entry">
                      <span className={`transcript-role ${entry.role}`}>
                        {entry.role === 'user' ? 'you' : entry.role === 'tool' ? 'db' : 'ai'}
                      </span>
                      <span className={`transcript-text ${entry.streaming ? 'streaming' : ''}`}>
                        {entry.text}
                      </span>
                    </div>
                  ))}
                  <div ref={transcriptEndRef} />
                </>
              )}
            </div>
          </div>

          <div className="panel stats-panel">
            <div className="panel-body">
              <div className="stat-cell">
                <span className="stat-label">latency</span>
                <span className="stat-value">{stats.latency}</span>
              </div>
              <div className="stat-cell">
                <span className="stat-label">stt</span>
                <span className="stat-value">{stats.stt}</span>
              </div>
              <div className="stat-cell">
                <span className="stat-label">tokens</span>
                <span className="stat-value">{stats.tokens}</span>
              </div>
              <div className="stat-cell">
                <span className="stat-label">state</span>
                <span className="stat-value">{callState === STATES.HOLD ? 'on hold' : callState}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
