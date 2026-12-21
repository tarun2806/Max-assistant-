import React, { useEffect, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Activity, Server, Database, Terminal, AlertCircle, Heart } from 'lucide-react';
import axios from 'axios';

const API_BASE_URL = 'http://127.0.0.1:8000';

const DebugHUD = ({ isOpen, onClose }) => {
    const [debugData, setDebugData] = useState(null);
    const [polling, setPolling] = useState(true);

    useEffect(() => {
        if (!isOpen || !polling) return;
        
        const fetchDebug = async () => {
            try {
                const res = await axios.get(`${API_BASE_URL}/debug/snapshot`);
                setDebugData(res.data);
            } catch {
                console.warn("Debug HUD Fetch Failed");
            }
        };
        
        fetchDebug();
        const interval = setInterval(fetchDebug, 2000); // 2s Refresh
        return () => clearInterval(interval);
    }, [isOpen, polling]);

    if (!isOpen) return null;

    return (
        <AnimatePresence>
            <motion.div 
                initial={{ x: '100%' }}
                animate={{ x: 0 }}
                exit={{ x: '100%' }}
                className="fixed right-0 top-0 bottom-0 w-[500px] bg-[#050510]/95 backdrop-blur-xl border-l border-white/10 z-[100] shadow-2xl flex flex-col font-mono text-xs text-gray-300"
            >
                {/* Header */}
                <div className="p-4 border-b border-white/10 flex justify-between items-center bg-black/20">
                    <div className="flex items-center gap-2 text-max-cyan">
                        <Terminal size={14} />
                        <span className="font-bold tracking-widest">SYSTEM_DEBUG_HUD</span>
                    </div>
                    <div className="flex gap-4">
                        <button onClick={() => setPolling(!polling)} className={`hover:text-white ${polling ? 'text-green-400' : 'text-red-400'}`}>
                            {polling ? 'LIVE' : 'PAUSED'}
                        </button>
                        <button onClick={onClose} className="hover:text-white">CLOSE</button>
                    </div>
                </div>

                {/* Content */}
                <div className="flex-1 overflow-y-auto p-4 space-y-6 custom-scroll">
                    
                    {/* 1. KERNEL STATE */}
                    <div className="space-y-2">
                        <h3 className="text-[10px] uppercase tracking-wider text-gray-500 flex items-center gap-2">
                            <Server size={10} /> Kernel Status
                        </h3>
                        <div className="p-3 bg-black/40 rounded border border-white/5 flex items-center justify-between">
                            <span className="text-white font-bold">{debugData?.kernel_state || "UNKNOWN"}</span>
                            <span className="text-[10px] opacity-50">{debugData?.system_vitals?.uptime || "0s"} uptime</span>
                        </div>
                    </div>

                    {/* 2. AGENT SWARM */}
                    <div className="space-y-2">
                        <h3 className="text-[10px] uppercase tracking-wider text-gray-500 flex items-center gap-2">
                            <Activity size={10} /> Neural Swarm
                        </h3>
                        <div className="grid grid-cols-2 gap-2">
                            {debugData?.active_agents && Object.entries(debugData.active_agents).map(([name, status]) => (
                                <div key={name} className="p-2 bg-white/5 rounded flex items-center justify-between border border-white/5">
                                    <span className="truncate">{name}</span>
                                    <div className="flex items-center gap-2">
                                        <span className={`w-1.5 h-1.5 rounded-full ${status.status === 'active' ? 'bg-emerald-400' : 'bg-red-500'}`} />
                                    </div>
                                </div>
                            ))}
                        </div>
                    </div>

                    {/* 3. EVENT BUS LOG */}
                    <div className="space-y-2">
                        <h3 className="text-[10px] uppercase tracking-wider text-gray-500 flex items-center gap-2">
                            <Database size={10} /> Event Stream (Last 20)
                        </h3>
                        <div className="space-y-1">
                            {debugData?.event_log && Object.entries(debugData.event_log).map(([sender, events]) => (
                                <div key={sender} className="space-y-1">
                                    <div className="text-[9px] text-max-cyan/60 px-1 pt-2">{sender}</div>
                                    {events.slice().reverse().map((evt, i) => (
                                        <div key={i} className="p-2 bg-black/40 rounded border-l-2 border-white/10 text-[10px] flex flex-col gap-1">
                                            <div className="flex justify-between opacity-80">
                                                <span className="text-white">{evt.type}</span>
                                                <span>{new Date(evt.ts * 1000).toLocaleTimeString().split(' ')[0]}</span>
                                            </div>
                                            <div className="opacity-40 truncate">{JSON.stringify(evt.payload || evt.preview)}</div>
                                        </div>
                                    ))}
                                </div>
                            ))}
                        </div>
                    </div>

                </div>
            </motion.div>
        </AnimatePresence>
    );
};

export default DebugHUD;
