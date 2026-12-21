import React, { useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { X, Volume2, Shield, Brain, Sliders, Trash2 } from 'lucide-react';
import axios from 'axios';

const API_BASE_URL = 'http://localhost:8000';

const SettingsModal = ({ isOpen, onClose }) => {
    const [isPurging, setIsPurging] = useState(false);

    const handlePurge = async () => {
        if (!window.confirm("NEURAL PURGE: Are you sure you want to erase all memory context?")) return;

        setIsPurging(true);
        try {
            // Need a backend route for purging memory - for now we can call system action or specific route
            await axios.post(`${API_BASE_URL}/input`, { text: "forget everything" });
            alert("Neural context purged successfully.");
            window.location.reload(); // Refresh to clear local state
        } catch {
            alert("Purge failed.");
        } finally {
            setIsPurging(false);
        }
    };

    return (
        <AnimatePresence>
            {isOpen && (
                <div className="fixed inset-0 z-[100] flex items-center justify-center p-4">
                    <motion.div
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        exit={{ opacity: 0 }}
                        onClick={onClose}
                        className="absolute inset-0 bg-black/80 backdrop-blur-md"
                    />

                    <motion.div
                        initial={{ scale: 0.95, opacity: 0, y: 20 }}
                        animate={{ scale: 1, opacity: 1, y: 0 }}
                        exit={{ scale: 0.95, opacity: 0, y: 20 }}
                        className="relative w-full max-w-xl overflow-hidden glass-panel shadow-[0_0_100px_rgba(0,0,0,0.5)] border-white/20"
                    >
                        {/* Header */}
                        <div className="flex items-center justify-between p-8 border-b border-white/5">
                            <div className="flex flex-col gap-1">
                                <h2 className="text-2xl font-bold font-outfit text-white">System Calibration</h2>
                                <p className="text-[10px] uppercase font-bold tracking-[0.3em] text-max-cyan/60">Configure MAX's Neural Profile</p>
                            </div>
                            <button
                                onClick={onClose}
                                className="p-3 rounded-2xl bg-white/5 text-gray-400 hover:text-white"
                            >
                                <X size={20} />
                            </button>
                        </div>

                        {/* Content */}
                        <div className="p-8 space-y-10 max-h-[70vh] overflow-y-auto no-scrollbar">

                            {/* Voice Persona */}
                            <div className="space-y-6">
                                <div className="flex items-center justify-between">
                                    <label className="flex items-center gap-3 text-sm font-bold text-gray-300 uppercase tracking-widest">
                                        <Volume2 size={16} className="text-max-cyan" /> Voice Persona
                                    </label>
                                    <span className="text-[10px] text-gray-500 font-bold uppercase">Neural Engine v2.8</span>
                                </div>
                                <div className="grid grid-cols-2 gap-4">
                                    {['MAX (Calm)', 'MAX (Cyber)', 'Nova (Futuristic)', 'Zephyr (Soft)'].map((p) => (
                                        <button key={p} className={`p-4 rounded-3xl border text-xs font-bold transition-all ${p.includes('Calm') ? 'border-max-cyan bg-max-cyan/10' : 'border-white/5 bg-white/5 hover:border-white/20'}`}>
                                            {p}
                                        </button>
                                    ))}
                                </div>
                            </div>

                            {/* Sliders */}
                            <div className="space-y-8">
                                <div className="space-y-4">
                                    <div className="flex justify-between items-center text-[11px] font-bold uppercase tracking-widest text-gray-400">
                                        <span>Speech Speed</span>
                                        <span className="text-max-cyan">1.0x</span>
                                    </div>
                                    <input type="range" className="w-full accent-max-cyan" />
                                </div>
                                <div className="space-y-4">
                                    <div className="flex justify-between items-center text-[11px] font-bold uppercase tracking-widest text-gray-400">
                                        <span>Neural Temperature</span>
                                        <span className="text-max-purple">0.7 (Stable)</span>
                                    </div>
                                    <input type="range" className="w-full accent-max-purple" />
                                </div>
                            </div>

                            {/* Toggles */}
                            <div className="space-y-4">
                                <div className="p-5 rounded-[2rem] bg-white/5 border border-white/10 flex items-center justify-between hover:bg-white/10 transition-colors">
                                    <div className="flex items-center gap-4">
                                        <div className="w-10 h-10 rounded-xl bg-max-cyan/10 flex items-center justify-center text-max-cyan">
                                            <Brain size={18} />
                                        </div>
                                        <div>
                                            <h4 className="text-white text-sm font-bold">Continuity Memory</h4>
                                            <p className="text-[10px] text-gray-500 uppercase font-bold mt-1">Remember previous context</p>
                                        </div>
                                    </div>
                                    <div className="w-12 h-6 bg-max-cyan/40 rounded-full relative p-1 cursor-pointer">
                                        <div className="w-4 h-4 bg-white rounded-full ml-auto" />
                                    </div>
                                </div>

                                <div className="p-5 rounded-[2rem] bg-white/5 border border-white/10 flex items-center justify-between hover:bg-white/10 transition-colors">
                                    <div className="flex items-center gap-4">
                                        <div className="w-10 h-10 rounded-xl bg-max-purple/10 flex items-center justify-center text-max-purple">
                                            <Shield size={18} />
                                        </div>
                                        <div>
                                            <h4 className="text-white text-sm font-bold">Privacy Mode</h4>
                                            <p className="text-[10px] text-gray-500 uppercase font-bold mt-1">No external network calls</p>
                                        </div>
                                    </div>
                                    <div className="w-12 h-6 bg-max-purple/40 rounded-full relative p-1 cursor-pointer">
                                        <div className="w-4 h-4 bg-white rounded-full ml-auto" />
                                    </div>
                                </div>
                            </div>
                        </div>

                        {/* Footer */}
                        <div className="p-8 bg-black/40 flex justify-between items-center border-t border-white/5">
                            <button
                                onClick={handlePurge}
                                disabled={isPurging}
                                className="flex items-center gap-2 text-[10px] font-bold uppercase tracking-[0.2em] text-red-500/60 hover:text-red-500 disabled:opacity-30 transition-all"
                            >
                                <Trash2 size={12} /> {isPurging ? 'PURGING...' : 'PURGE ALL MEMORY'}
                            </button>
                            <button
                                onClick={onClose}
                                className="px-8 py-3 rounded-2xl bg-gradient-to-tr from-max-cyan to-max-purple text-white font-bold text-sm shadow-[0_0_40px_rgba(74, 222, 128, 0.2)] hover:brightness-110 active:scale-95 transition-all"
                            >
                                Apply Changes
                            </button>
                        </div>
                    </motion.div>
                </div>
            )}
        </AnimatePresence>
    );
};

export default SettingsModal;
