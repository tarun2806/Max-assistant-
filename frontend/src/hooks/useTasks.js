import { useState, useRef, useCallback } from 'react';
import axios from 'axios';

/**
 * Integrates authenticated Phase 8 Autonomous Task Execution endpoints (/tasks/*).
 * Updates strictly from real backend task records (no fake progress or placeholders).
 */
export function useTasks(apiBaseUrl) {
    const [tasks, setTasks] = useState([]);
    const [activeTask, setActiveTask] = useState(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState(null);
    const busyRef = useRef(false);

    const refreshTasks = useCallback(async () => {
        try {
            const res = await axios.get(`${apiBaseUrl}/tasks`, { timeout: 10000 });
            setTasks(res.data?.tasks || []);
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to load tasks.');
        }
    }, [apiBaseUrl]);

    const createTask = useCallback(async (requestText) => {
        if (busyRef.current || !requestText?.trim()) return null;
        busyRef.current = true;
        setLoading(true);
        setError(null);
        try {
            const res = await axios.post(`${apiBaseUrl}/tasks`, { request: requestText.trim() }, { timeout: 30000 });
            const task = res.data?.task || null;
            setActiveTask(task);
            await refreshTasks();
            return task;
        } catch (err) {
            setError(err?.response?.data?.detail || 'Task execution failed.');
            return null;
        } finally {
            setLoading(false);
            busyRef.current = false;
        }
    }, [apiBaseUrl, refreshTasks]);

    const approveTask = useCallback(async (task) => {
        const pendingStep = task?.steps?.find((s) => s.status === 'awaiting_approval' && s.approval_token);
        if (busyRef.current || !task?.task_id || !pendingStep) return;
        busyRef.current = true;
        setLoading(true);
        setError(null);
        try {
            const res = await axios.post(
                `${apiBaseUrl}/tasks/${task.task_id}/approve`,
                { confirmation_token: pendingStep.approval_token },
                { timeout: 30000 }
            );
            setActiveTask(res.data?.task || null);
            await refreshTasks();
        } catch (err) {
            setError(err?.response?.data?.detail || 'Task approval failed.');
        } finally {
            setLoading(false);
            busyRef.current = false;
        }
    }, [apiBaseUrl, refreshTasks]);

    const cancelTask = useCallback(async (taskId) => {
        if (!taskId) return;
        setError(null);
        try {
            const res = await axios.post(`${apiBaseUrl}/tasks/${taskId}/cancel`, {}, { timeout: 10000 });
            setActiveTask(res.data?.task || null);
            await refreshTasks();
        } catch (err) {
            setError(err?.response?.data?.detail || 'Task cancellation failed.');
        }
    }, [apiBaseUrl, refreshTasks]);

    return { tasks, activeTask, loading, error, refreshTasks, createTask, approveTask, cancelTask };
}

export default useTasks;
