import { useState, useEffect, useRef, useCallback } from 'react';
import axios from 'axios';

export const WS_STATUS = {
    CONNECTING: 'CONNECTING',
    OPEN: 'OPEN',
    CLOSED: 'CLOSED',
    RECOVERING: 'RECOVERING',
    ERROR: 'ERROR'
};

const useWebSocket = (baseWsUrl, healthUrl, ticketUrl, onMessage) => {
    const [status, setStatus] = useState(WS_STATUS.CLOSED);
    const ws = useRef(null);
    const reconnectAttempt = useRef(0);
    const reconnectTimer = useRef(null);
    const maxReconnectDelay = 30000;
    const isUnmounting = useRef(false);
    const onMessageRef = useRef(onMessage);

    useEffect(() => {
        onMessageRef.current = onMessage;
    }, [onMessage]);

    const connectRef = useRef(null);

    const handleReconnect = useCallback(() => {
        if (isUnmounting.current) return;

        const delay = Math.min(1000 * Math.pow(2, reconnectAttempt.current), maxReconnectDelay);
        reconnectAttempt.current += 1;

        if (reconnectAttempt.current >= 3) {
            setStatus(WS_STATUS.RECOVERING);
        } else {
            setStatus(WS_STATUS.CONNECTING);
        }

        if (reconnectTimer.current) clearTimeout(reconnectTimer.current);
        reconnectTimer.current = setTimeout(() => connectRef.current?.(), delay);
    }, []);

    const connect = useCallback(async () => {
        if (isUnmounting.current) return;

        if (ws.current && (ws.current.readyState === WebSocket.OPEN || ws.current.readyState === WebSocket.CONNECTING)) {
            return;
        }

        await Promise.resolve();
        setStatus(WS_STATUS.CONNECTING);

        try {
            await axios.get(healthUrl, { timeout: 2000 });
        } catch {
            setStatus(WS_STATUS.CONNECTING);
            handleReconnect();
            return;
        }

        let ticket = null;
        try {
            const res = await axios.post(ticketUrl, {}, { timeout: 3000 });
            ticket = res.data?.ticket;
        } catch {
            console.warn("WS: Unable to obtain authentication ticket.");
            setStatus(WS_STATUS.ERROR);
            handleReconnect();
            return;
        }

        if (!ticket || isUnmounting.current) return;

        try {
            const separator = baseWsUrl.includes('?') ? '&' : '?';
            const socket = new WebSocket(`${baseWsUrl}${separator}ticket=${encodeURIComponent(ticket)}`);
            ws.current = socket;

            socket.onopen = () => {
                setStatus(WS_STATUS.OPEN);
                reconnectAttempt.current = 0;
            };

            socket.onmessage = (event) => {
                try {
                    const data = JSON.parse(event.data);
                    if (onMessageRef.current) onMessageRef.current(data);
                } catch (e) {
                    console.error("WS: Message Parse Error", e);
                }
            };

            socket.onclose = () => {
                if (isUnmounting.current) return;
                setStatus(WS_STATUS.CONNECTING);
                ws.current = null;
                handleReconnect();
            };

            socket.onerror = () => {
                console.warn("WS: Protocol Error (will auto-reconnect)");
            };
        } catch {
            handleReconnect();
        }
    }, [baseWsUrl, healthUrl, ticketUrl, handleReconnect]);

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
            if (reconnectTimer.current) {
                clearTimeout(reconnectTimer.current);
                reconnectTimer.current = null;
            }
            if (ws.current) {
                ws.current.close();
                ws.current = null;
            }
        };
    }, [connect]);

    return status;
};

export default useWebSocket;
