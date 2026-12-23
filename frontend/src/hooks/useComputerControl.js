import { useState, useRef, useCallback } from 'react';
import axios from 'axios';

/**
 * Integrates authenticated computer-control endpoints scoped to sessionId:
 *   GET  /control/status
 *   POST /control/action
 *   POST /control/confirm
 *   POST /control/cancel
 * Includes duplicate-submission guard (submittingRef) and clean state resets.
 */
export function useComputerControl(apiBaseUrl, sessionId = '') {
    const [controlState, setControlState] = useState({
        state: 'idle',
        action: null,
        message: '',
        audit_id: null,
        confirmation_token: null,
        pendingAction: null,
        pendingParams: {},
        error: null,
    });
    const submittingRef = useRef(false);

    const refreshStatus = useCallback(async () => {
        try {
            const res = await axios.get(`${apiBaseUrl}/control/status`, {
                params: sessionId ? { session_id: sessionId } : {},
                timeout: 10000,
            });
            setControlState((prev) => ({
                ...prev,
                state: res.data?.state || prev.state,
                action: res.data?.action || null,
                message: res.data?.message || '',
                audit_id: res.data?.audit_id || null,
            }));
        } catch {
            // Preserve current UI state on transient status errors
        }
    }, [apiBaseUrl, sessionId]);

    const requestAction = useCallback(async (action, params = {}) => {
        if (submittingRef.current) return { ok: false, state: 'busy', error: 'duplicate_submission' };
        submittingRef.current = true;
        setControlState((prev) => ({ ...prev, state: 'requested', action, message: `Requested ${action}.`, error: null }));
        try {
            const res = await axios.post(
                `${apiBaseUrl}/control/action`,
                { action, params, session_id: sessionId || undefined },
                { timeout: 20000 }
            );
            const data = res.data || {};
            setControlState({
                state: data.state || (data.ok ? 'completed' : 'failed'),
                action: data.action || action,
                message: data.message || '',
                audit_id: data.audit_id || null,
                confirmation_token: data.confirmation_token || null,
                pendingAction: data.state === 'awaiting_approval' ? action : null,
                pendingParams: data.state === 'awaiting_approval' ? params : {},
                error: data.error || null,
            });
            return data;
        } catch (err) {
            const msg = err?.response?.data?.detail || 'Computer-control request failed.';
            setControlState((prev) => ({ ...prev, state: 'failed', message: msg, error: msg }));
            return { ok: false, state: 'failed', error: msg };
        } finally {
            submittingRef.current = false;
        }
    }, [apiBaseUrl, sessionId]);

    const approvePending = useCallback(async () => {
        if (submittingRef.current || !controlState.confirmation_token || !controlState.pendingAction) return;
        submittingRef.current = true;
        setControlState((prev) => ({ ...prev, state: 'approved', message: 'Approved; executing...' }));
        try {
            const res = await axios.post(`${apiBaseUrl}/control/confirm`, {
                decision: 'approve',
                confirmation_token: controlState.confirmation_token,
                session_id: sessionId || undefined,
            }, { timeout: 20000 });
            const data = res.data || {};
            setControlState({
                state: data.state || (data.ok ? 'completed' : 'failed'),
                action: data.action || controlState.pendingAction,
                message: data.message || '',
                audit_id: data.audit_id || null,
                confirmation_token: null,
                pendingAction: null,
                pendingParams: {},
                error: data.error || null,
            });
        } catch (err) {
            const msg = err?.response?.data?.detail || 'Approval failed.';
            setControlState((prev) => ({ ...prev, state: 'failed', message: msg, confirmation_token: null, pendingAction: null, pendingParams: {}, error: msg }));
        } finally {
            submittingRef.current = false;
        }
    }, [apiBaseUrl, controlState.confirmation_token, controlState.pendingAction, sessionId]);

    const cancelControl = useCallback(async () => {
        try {
            if (controlState.confirmation_token) {
                await axios.post(`${apiBaseUrl}/control/confirm`, {
                    decision: 'cancel',
                    confirmation_token: controlState.confirmation_token,
                    session_id: sessionId || undefined,
                    action: controlState.pendingAction,
                }, { timeout: 10000 });
            } else {
                await axios.post(`${apiBaseUrl}/control/cancel`, {
                    session_id: sessionId || undefined,
                }, { timeout: 10000 });
            }
        } finally {
            submittingRef.current = false;
            setControlState({
                state: 'cancelled',
                action: controlState.pendingAction || controlState.action,
                message: 'Action cancelled.',
                audit_id: null,
                confirmation_token: null,
                pendingAction: null,
                pendingParams: {},
                error: null,
            });
        }
    }, [apiBaseUrl, controlState.action, controlState.confirmation_token, controlState.pendingAction, sessionId]);

    return { controlState, refreshStatus, requestAction, approvePending, cancelControl };
}

export default useComputerControl;
