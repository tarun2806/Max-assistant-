import React, { useEffect, useRef, useState, useImperativeHandle, forwardRef } from 'react';
import { VideoOff, Cpu, HardDrive, Wifi, Activity, Zap, Camera } from 'lucide-react';
import './LeftPanel.css';

const LeftPanel = forwardRef(({ metrics = {}, isCameraActive = false }, ref) => {
  const {
    cpu = 0,
    memory = 0,
    temp = 0,
    network = 32,
    gpu = 0
  } = metrics;

  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const streamRef = useRef(null);
  const [hasVideo, setHasVideo] = useState(false);

  // Optical Handshake - Optimized for React Lifecycle
  const setupCamera = async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ 
        video: { width: 640, height: 480, facingMode: 'user' } 
      });
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        setHasVideo(true);
      }
    } catch (err) {
      console.warn("📹 Visual Cortex Offline:", err);
      setHasVideo(false);
    }
  };

  useEffect(() => {
    let active = true;
    
    async function init() {
      // Only start camera if isCameraActive is true
      if (!isCameraActive) {
        // Stop any existing stream
        if (streamRef.current) {
          streamRef.current.getTracks().forEach(t => t.stop());
          streamRef.current = null;
        }
        setHasVideo(false);
        return;
      }
      
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ 
          video: { width: 640, height: 480, facingMode: 'user' } 
        });
        if (!active) {
          stream.getTracks().forEach(t => t.stop());
          return;
        }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          setHasVideo(true);
        }
      } catch (err) {
        if (active) {
          console.warn("📹 Visual Cortex Offline:", err);
          setHasVideo(false);
        }
      }
    }
    
    init();
    
    return () => {
      active = false;
      if (streamRef.current) {
        streamRef.current.getTracks().forEach(track => track.stop());
      }
    };
  }, [isCameraActive]); // Re-run when isCameraActive changes

  // Ensure srcObject is reapplied if component re-renders and ref targets change
  useEffect(() => {
    if (hasVideo && videoRef.current && streamRef.current && !videoRef.current.srcObject) {
      videoRef.current.srcObject = streamRef.current;
    }
  }, [hasVideo]);

  // Expose capture method to parent
  useImperativeHandle(ref, () => ({
    captureFrame: () => {
      if (!hasVideo || !videoRef.current || !canvasRef.current) return null;
      const canvas = canvasRef.current;
      const video = videoRef.current;
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      const ctx = canvas.getContext('2d');
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL('image/jpeg', 0.8).split(',')[1];
    }
  }));

  const dataSeries = [
    { id: 'CPU', val: cpu, label: 'Central Core', color: 'var(--accent-primary)' },
    { id: 'MEM', val: memory, label: 'Neural Buffer', color: 'var(--accent-secondary)' },
    { id: 'GPU', val: gpu, label: 'Render Node', color: 'var(--status-active)' },
  ];

  return (
    <div className="luxe-sidebar">
      <div className="luxe-panel-v2 visual-stage">
        <div className="panel-chrome">
          <Camera size={12} className="meta-icon" />
          <span className="panel-title">VISUAL_CORTEX</span>
          {hasVideo && <div className="live-indicator-dot" />}
        </div>
        
        <div className="video-viewport">
          {/* Video element is always present to stabilize the Ref association */}
          <video 
            ref={videoRef} 
            autoPlay 
            playsInline 
            muted 
            className={`neural-feed ${hasVideo ? 'visible' : 'hidden'}`} 
          />
          
          {!hasVideo && (
            <div className="video-placeholder">
              <VideoOff size={32} />
              <p>FEED_STALLED</p>
              <button className="reengage-btn" onClick={setupCamera}>RE-ENGAGE</button>
            </div>
          )}
          <canvas ref={canvasRef} style={{ display: 'none' }} />
        </div>
      </div>

      <div className="luxe-panel-v2">
        <div className="panel-chrome">
          <Activity size={12} className="meta-icon" />
          <span className="panel-title">SYSTEM_CORE</span>
        </div>
        
        <div className="core-stats-grid">
          {dataSeries.map(stat => (
            <div key={stat.id} className="luxe-core-card">
              <div className="card-top">
                <span className="card-id">{stat.id}</span>
                <span className="card-val">{stat.val}%</span>
              </div>
              <div className="card-progress">
                <div className="bar-bg">
                  <div className="bar-fill" style={{ width: `${stat.val}%`, backgroundColor: stat.color }} />
                </div>
              </div>
              <span className="card-label">{stat.label}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="luxe-panel-v2">
        <div className="panel-chrome">
          <Zap size={12} className="meta-icon" />
          <span className="panel-title">TELEMETRY_LINK</span>
        </div>
        
        <div className="telemetry-list">
          <div className="tele-item">
            <span className="tele-label">NODE_LATENCY</span>
            <span className="tele-val mono">0.04 MS</span>
          </div>
          <div className="tele-item">
            <span className="tele-label">SYSTEM_TEMP</span>
            <span className="tele-val mono">{temp}°C</span>
          </div>
          <div className="tele-item">
            <span className="tele-label">NET_STABILITY</span>
            <span className="tele-val mono">{network}%</span>
            <div className="tele-spark">
               {[1,2,3,4,5].map(i => <div key={i} className={`spark-node ${i <= (network / 20) ? 'active' : ''}`} />)}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
});

export default LeftPanel;
