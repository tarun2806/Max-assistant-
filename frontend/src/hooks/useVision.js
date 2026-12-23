import { useState, useRef, useEffect, useCallback } from 'react';
import axios from 'axios';

const ALLOWED_TYPES = ['image/jpeg', 'image/png', 'image/webp'];
const MAX_IMAGE_BYTES = 10 * 1024 * 1024;

/**
 * Integrates authenticated backend visual endpoints (/vision/analyze, /vision/screenshot).
 * Never auto-captures screenshots, never auto-activates camera, and revokes object URLs cleanly.
 */
export function useVision(apiBaseUrl) {
    const [selectedFile, setSelectedFile] = useState(null);
    const [previewUrl, setPreviewUrl] = useState(null);
    const [loading, setLoading] = useState(false);
    const [result, setResult] = useState(null);
    const [error, setError] = useState(null);
    const abortRef = useRef(null);

    const revokePreview = useCallback((url) => {
        if (url) URL.revokeObjectURL(url);
    }, []);

    const clearSelection = useCallback(() => {
        if (abortRef.current) {
            abortRef.current.abort();
            abortRef.current = null;
        }
        setPreviewUrl((prev) => {
            revokePreview(prev);
            return null;
        });
        setSelectedFile(null);
        setLoading(false);
        setError(null);
    }, [revokePreview]);

    const selectFile = useCallback((file) => {
        setError(null);
        setResult(null);
        if (!file) {
            clearSelection();
            return;
        }
        if (!ALLOWED_TYPES.includes(file.type)) {
            setError('Unsupported format. Please select a JPEG, PNG, or WebP image.');
            return;
        }
        if (file.size > MAX_IMAGE_BYTES) {
            setError('Image exceeds 10 MB limit.');
            return;
        }
        const nextUrl = URL.createObjectURL(file);
        setPreviewUrl((prev) => {
            revokePreview(prev);
            return nextUrl;
        });
        setSelectedFile(file);
    }, [clearSelection, revokePreview]);

    const analyzeImage = useCallback(async (prompt = 'Describe what you see.') => {
        if (!selectedFile) {
            setError('Please select an image first.');
            return;
        }
        if (abortRef.current) abortRef.current.abort();
        const controller = new AbortController();
        abortRef.current = controller;

        setLoading(true);
        setError(null);
        try {
            const form = new FormData();
            form.append('file', selectedFile);
            const res = await axios.post(
                `${apiBaseUrl}/vision/analyze?prompt=${encodeURIComponent(prompt)}`,
                form,
                { signal: controller.signal, timeout: 45000 }
            );
            setResult(res.data);
            if (res.data?.error) setError(res.data.error);
        } catch (err) {
            if (axios.isCancel(err) || err?.code === 'ERR_CANCELED') {
                setError('Analysis cancelled.');
            } else {
                setError(err?.response?.data?.detail || 'Visual analysis failed.');
            }
        } finally {
            setLoading(false);
            if (abortRef.current === controller) abortRef.current = null;
        }
    }, [apiBaseUrl, selectedFile]);

    const captureScreenshot = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const res = await axios.post(`${apiBaseUrl}/vision/screenshot`, {}, { timeout: 15000 });
            setResult({ source_type: 'screenshot', path: res.data?.path, status: res.data?.status });
        } catch (err) {
            setError(err?.response?.data?.detail || 'Screenshot capture failed (check Screen Recording permission).');
        } finally {
            setLoading(false);
        }
    }, [apiBaseUrl]);

    useEffect(() => {
        return () => {
            if (abortRef.current) abortRef.current.abort();
            setPreviewUrl((prev) => {
                revokePreview(prev);
                return null;
            });
        };
    }, [revokePreview]);

    return {
        selectedFile,
        previewUrl,
        loading,
        result,
        error,
        selectFile,
        clearSelection,
        analyzeImage,
        captureScreenshot,
    };
}

export default useVision;
