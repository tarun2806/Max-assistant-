import { useRef, useCallback, useEffect, useState } from 'react';

export const useVoice = ({ onResult, onStart, onEnd, onError }) => {
    const synthRef = useRef(window.speechSynthesis);
    const [voices, setVoices] = useState([]);

    // Config
    // WAKE WORD REMOVED - DIRECT COMMAND MODE ONLY

    // --- 🔊 VOICE LOADER ---
    useEffect(() => {
        const loadVoices = () => {
            const vs = window.speechSynthesis.getVoices();
            if (vs.length > 0) setVoices(vs);
        };
        loadVoices();
        if (window.speechSynthesis.onvoiceschanged !== undefined) {
            window.speechSynthesis.onvoiceschanged = loadVoices;
        }
    }, []);

    // --- 🎤 OPTIMIZED WHISPER EAR (BACKEND) ---
    const [isRecording, setIsRecording] = useState(false);
    const mediaRecorderRef = useRef(null);
    const audioChunksRef = useRef([]);

    const startRecordingBackend = useCallback(async () => {
        try {
            // 🔒 CHECK IF STT IS BUSY (Prevent concurrent requests)
            try {
                const healthCheck = await fetch('http://localhost:8000/system/health');
                const healthData = await healthCheck.json();
                if (healthData.stt.busy) {
                    console.warn("STT is busy processing another request.");
                    if (onError) onError("STT service is busy. Please wait.");
                    return;
                }
                if (!healthData.stt.ready) {
                    console.warn("STT service not ready.");
                    if (onError) onError("STT service is initializing.");
                    return;
                }
            } catch (err) {
                console.warn("Could not check STT health, proceeding anyway:", err);
            }

            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            const mediaRecorder = new MediaRecorder(stream);
            mediaRecorderRef.current = mediaRecorder;
            audioChunksRef.current = [];

            mediaRecorder.ondataavailable = (e) => {
                if (e.data.size > 0) {
                    audioChunksRef.current.push(e.data);
                    console.log(`📼 Audio chunk: ${e.data.size} bytes`);
                }
            };

            mediaRecorder.onstop = async () => {
                console.log(`🎤 Recording stopped. Chunks: ${audioChunksRef.current.length}`);
                const audioBlob = new Blob(audioChunksRef.current, { type: 'audio/wav' });
                console.log(`🎵 Audio blob: ${audioBlob.size} bytes`);
                // Note: Real production would use a proper library to ensure 16kHz WAV format
                // For this optimization, we send the blob to our new backend STT engine
                const formData = new FormData();
                formData.append('file', audioBlob, 'command.wav');

                if (onStart) onStart(); // Indicate "thinking"

                try {
                    const apiUrl = 'http://localhost:8000'; // Defaulting for direct access
                    console.log(`🚀 Sending to ${apiUrl}/stt...`);
                    const res = await fetch(`${apiUrl}/stt`, {
                        method: 'POST',
                        body: formData
                    });
                    const data = await res.json();
                    console.log(`📝 STT Response:`, JSON.stringify(data, null, 2));
                    if (data.status === "ok" && data.text) {
                        console.log(`✅ Transcript: "${data.text}"`);
                        if (onResult) onResult(data.text);
                    } else {
                        console.warn(`⚠️ STT Rejected (Empty/Error):`, data);
                        if (onError) onError(data.reason || "No speech detected. Please speak louder.");
                    }
                } catch (err) {
                    console.error("STT Error:", err);
                    if (onError) onError(err);
                } finally {
                    if (onEnd) onEnd();
                }

                // Cleanup stream
                stream.getTracks().forEach(track => track.stop());
            };

            mediaRecorder.start();
            setIsRecording(true);

            // Auto-stop after 5 seconds (Fix 3: Short Windows)
            setTimeout(() => {
                if (mediaRecorder.state === 'recording') {
                    mediaRecorder.stop();
                    setIsRecording(false);
                }
            }, 5000);

        } catch (err) {
            console.error("Media Access Error:", err);
            if (onError) onError("permission_denied");
        }
    }, [onResult, onStart, onEnd, onError]);

    const stopRecordingBackend = useCallback(() => {
        if (mediaRecorderRef.current && mediaRecorderRef.current.state === 'recording') {
            mediaRecorderRef.current.stop();
            setIsRecording(false);
        }
    }, []);

    const speak = useCallback((text, onSpeakStart, onSpeakEnd) => {
        if (!synthRef.current) return;
        synthRef.current.cancel();

        const utterance = new SpeechSynthesisUtterance(text);
        const availableVoices = voices.length > 0 ? voices : synthRef.current.getVoices();
        const preferredVoice = availableVoices.find(v =>
            v.name.includes("Google US English") ||
            v.name.includes("Samantha")
        ) || availableVoices[0];

        if (preferredVoice) utterance.voice = preferredVoice;
        utterance.rate = 1.1;

        utterance.onstart = () => { if (onSpeakStart) onSpeakStart(); };
        utterance.onend = () => { if (onSpeakEnd) onSpeakEnd(); };

        synthRef.current.speak(utterance);
    }, [voices]);

    useEffect(() => {
        const currentRecorder = mediaRecorderRef.current;
        const currentSynth = synthRef.current;
        return () => {
            if (currentRecorder?.state === 'recording') currentRecorder.stop();
            currentSynth?.cancel();
        };
    }, []);

    return {
        startListening: startRecordingBackend,
        stopListening: stopRecordingBackend,
        startWakeWordListener: useCallback(() => { }, []),
        speak,
        isRecording
    };
};
