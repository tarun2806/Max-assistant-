import { useState, useEffect, useRef, useCallback } from 'react';
import axios from 'axios';

export const WS_STATUS = {
    CONNECTING: 'CONNECTING',
    OPEN: 'OPEN',
    CLOSED: 'CLOSED',
    RECOVERING: 'RECOVERING',
    ERROR: 'ERROR'
};

const useWebSocket = (url, healthUrl, onMessage) => {
    const [status, setStatus] = useState(WS_STATUS.CLOSED);
    const ws = useRef(null);
    const reconnectAttempt = useRef(0);
    const maxReconnectDelay = 30000;
    const isUnmounting = useRef(false);
    const onMessageRef = useRef(onMessage);

    // Keep onMessage fresh without re-triggering effects
    useEffect(() => {
        onMessageRef.current = onMessage;
    }, [onMessage]);

    const connectRef = useRef(null);

    const handleReconnect = useCallback(() => {
        if (isUnmounting.current) return;
        
        const delay = Math.min(1000 * Math.pow(2, reconnectAttempt.current), maxReconnectDelay);
        reconnectAttempt.current += 1;
        
        // Transition to RECOVERING if we've tried multiple times
        if (reconnectAttempt.current >= 3) {
            setStatus(WS_STATUS.RECOVERING);
        } else {
            setStatus(WS_STATUS.CONNECTING);
        }
        
        console.log(`🔌 WS: Reconnecting in ${delay}ms... (Attempt ${reconnectAttempt.current})`);
        setTimeout(() => connectRef.current?.(), delay);
    }, []);

    const connect = useCallback(async () => {
        if (isUnmounting.current) return;
        
        if (ws.current && (ws.current.readyState === WebSocket.OPEN || ws.current.readyState === WebSocket.CONNECTING)) {
            return;
        }

        // Defer to next tick to avoid synchronous setState in useEffect
        await Promise.resolve();
        setStatus(WS_STATUS.CONNECTING);

        try {
            await axios.get(healthUrl, { timeout: 2000 });
        } catch {
            console.warn("📡 WS: Backend unreachable. Backing off...");
            setStatus(WS_STATUS.CONNECTING);
            handleReconnect();
            return;
        }

        try {
            console.log(`🔌 WS: Initializing connection to: ${url}`);
            const socket = new WebSocket(url);
            ws.current = socket;

            socket.onopen = () => {
                console.log("🧠 Neural Bridge: Online.");
                setStatus(WS_STATUS.OPEN);
                reconnectAttempt.current = 0;
            };

            socket.onmessage = (event) => {
                try {
                    const data = JSON.parse(event.data);
                    if (onMessageRef.current) onMessageRef.current(data);
                } catch (e) {
                    console.error("❌ WS: Message Parse Error", e);
                }
            };

            socket.onclose = (event) => {
                if (isUnmounting.current) return;
                console.warn(`🔌 WS: Connection Closed (Code: ${event.code}).`);
                setStatus(WS_STATUS.CONNECTING);
                ws.current = null;
                handleReconnect();
            };

            socket.onerror = () => {
                // Don't set ERROR here - only backend can trigger ERROR state
                console.warn("⚠️ WS: Protocol Error (will auto-reconnect)");
            };
        } catch (err) {
            console.error("❌ WS: Init Error.", err);
            handleReconnect();
        }
    }, [url, healthUrl, handleReconnect]);

    // Update the bridge ref whenever connect changes
    useEffect(() => {
        connectRef.current = connect;
    }, [connect]);

    useEffect(() => {
        isUnmounting.current = false;
        const initialConnect = setTimeout(() => {
            connect();
        }, 0);
        
        return () => {
            isUnmounting.current = true;
            clearTimeout(initialConnect);
            if (ws.current) {
                console.log("🔌 WS: Terminating Bridge.");
                ws.current.close();
                ws.current = null;
            }
        };
    }, [connect]);

    return status;
};

export default useWebSocket;
