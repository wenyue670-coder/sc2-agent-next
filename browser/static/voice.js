/* Shared voice controller for cockpit and floating HUD.
 *
 * Both UIs use the same logic: browser Web Speech recognition or cloud ASR,
 * then submit through the same form/command path. The floating window is not a
 * separate voice implementation.
 */

import { fetchJSON, activeSession } from "./api.js";
import { $, summarize, appendChat, activateTab } from "./state.js";

let stopActiveVoiceInput = null;

export function speak(text) {
  if (!("speechSynthesis" in window)) return;
  if (stopActiveVoiceInput) stopActiveVoiceInput();
  const utter = new SpeechSynthesisUtterance(text);
  utter.lang = "zh-CN";
  utter.rate = 1.0;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(utter);
}

function arrayBufferToBase64(buffer) {
  let binary = "";
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

export function createVoiceController(opts) {
  const voiceBtn = opts.button;
  const inputEl = opts.input;
  const formEl = opts.form;
  const resultEl = opts.result;
  const asrModeEl = opts.asrMode;
  const onStrategy = opts.onStrategy || (() => {});
  const onFinal = opts.onFinal || (() => {});

  let captureSession = "";
  let finalSent = false;
  let recognizing = false;
  let recognition = null;
  let mediaRecorder = null;
  let mediaChunks = [];
  let cloudStream = null;

  function setListening(on) {
    recognizing = on;
    voiceBtn.textContent = on ? "🔴" : "🎤";
    voiceBtn.classList.toggle("listening", on);
  }

  function stopVoiceInput() {
    if (recognition && recognizing) recognition.stop();
    setListening(false);
  }
  stopActiveVoiceInput = stopVoiceInput;

  async function stopCloudRecording() {
    if (!mediaRecorder) return;
    const originalSession = captureSession;
    const recorder = mediaRecorder;
    const stream = cloudStream;
    const chunks = mediaChunks;
    mediaRecorder = null;
    cloudStream = null;
    voiceBtn.disabled = true;
    try {
      // The final dataavailable event precedes stop, not the call to stop().
      await new Promise((resolve, reject) => {
        recorder.onstop = resolve;
        recorder.onerror = ev => reject(ev.error || new Error("录音失败"));
        recorder.stop();
      });
      stream?.getTracks().forEach(track => track.stop());
      const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
      if (!blob.size) throw new Error("没有录到声音");
      const buf = await blob.arrayBuffer();
      if (originalSession !== activeSession()) throw new Error("录音期间已换局，未发送");
      const res = await fetchJSON("/api/voice", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ quick:true, audio_base64: arrayBufferToBase64(buf), filename: "audio.webm" }),
      });
      if (originalSession !== activeSession()) return;
      if (res.ok !== false) {
        const text = (res.text || "").trim();
        inputEl.value = text;
        const summary = summarize(res);
        appendChat(text, true);
        appendChat(summary, false);
        resultEl.textContent = "🎤 " + text + " → " + summary;
        onStrategy(res);
        speak(summary);
      } else {
        const errText = summarize(res);
        resultEl.textContent = errText;
        speak(errText);
      }
    } catch (err) {
      const errText = "云端识别失败: " + err.message;
      resultEl.textContent = errText;
      speak("云端识别失败");
    } finally {
      stream?.getTracks().forEach(track => track.stop());
      voiceBtn.disabled = false;
      setListening(false);
    }
  }

  async function startCloudRecording() {
    try {
      cloudStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      resultEl.textContent = "无法访问麦克风: " + err.message;
      setListening(false);
      return;
    }
    if (!recognizing || captureSession !== activeSession()) {
      cloudStream.getTracks().forEach(track => track.stop());
      setListening(false);
      return;
    }
    try {
      const chunks = [];
      mediaChunks = chunks;
      mediaRecorder = new MediaRecorder(cloudStream);
      mediaRecorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunks.push(ev.data);
      };
      mediaRecorder.start();
    } catch (err) {
      cloudStream.getTracks().forEach(track => track.stop());
      resultEl.textContent = "录音启动失败。" + err.message;
      mediaRecorder = null;
      setListening(false);
    }
  }

  const browserAvailable = "webkitSpeechRecognition" in window || "SpeechRecognition" in window;
  if (browserAvailable) {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    recognition = new SR();
    recognition.lang = "zh-CN";
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.onresult = (ev) => {
      if (finalSent) return;
      let interim = "";
      let final = "";
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const transcript = ev.results[i][0].transcript;
        if (ev.results[i].isFinal) final += transcript;
        else interim += transcript;
      }
      inputEl.value = final || interim;
      if (final.trim() && captureSession !== activeSession()) {
        resultEl.textContent = "对局已变化，未发送语音。";
        recognition.stop();
        return;
      }
      if (final.trim()) {
        finalSent = true;
        resultEl.textContent = "🎤 " + final.trim();
        inputEl.value = final.trim();
        if (recognition) recognition.stop();
        if (formEl) formEl.requestSubmit();
        else onFinal(final.trim());
      }
    };
    recognition.onend = () => setListening(false);
    recognition.onerror = (ev) => {
      resultEl.textContent = "语音错误: " + (ev.error || "unknown");
      setListening(false);
    };
  }

  voiceBtn.addEventListener("click", () => {
    const useCloud = asrModeEl.value === "cloud";
    if (recognizing) {
      if (useCloud && mediaRecorder) {
        stopCloudRecording();
      } else if (recognition) {
        recognition.stop();
      }
      setListening(false);
      return;
    }

    resultEl.textContent = "正在聆听...";
    captureSession = activeSession();
    finalSent = false;
    setListening(true);

    if (useCloud) {
      startCloudRecording();
      return;
    }

    if (!recognition) {
      resultEl.textContent = "当前浏览器不支持语音识别，请选择云端模式";
      setListening(false);
      return;
    }

    try {
      recognition.start();
    } catch (err) {
      resultEl.textContent = "语音启动失败: " + err.message;
      setListening(false);
    }
  });
}

export function initVoice() {
  return createVoiceController({
    button: $("voice-btn"),
    input: $("command-input"),
    form: $("command-form"),
    result: $("command-result"),
    asrMode: $("asr-mode"),
    onStrategy: (res) => {
      if (res.strategy) {
        $("tactics-output").value = JSON.stringify(res.strategy, null, 2);
        activateTab("tactics");
      }
    },
  });
}
