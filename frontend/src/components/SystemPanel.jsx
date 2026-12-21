import React, { useContext } from 'react';
import { Shield, Activity, Cpu, Server } from 'lucide-react';
import { PerformanceContext } from '../state/PerformanceContext';

const SystemPanel = ({ kernelState, telemetry, agentStatus, hideHeader = false }) => {
    const { isLowPerf } = useContext(PerformanceContext);

    // Determine status color based on kernel state
    const getStatusColor = () => {
        switch (kernelState) {
            case 'ERROR': return 'text-red-500';
            case 'RECOVERING': return 'text-amber-500';
            case 'THINKING': return 'text-purple-400';
            case 'EXECUTING': return 'text-indigo-400';
            case 'BOOTING': return 'text-cyan-400';
            case 'DEGRADED': return 'text-orange-400';
            case 'SHUTTING_DOWN': return 'text-slate-500';
            default: return 'text-emerald-400';
        }
    };

    return (
        <div className={`flex flex-col gap-3 z-40 transition-opacity duration-500 ${isLowPerf ? 'opacity-80' : 'opacity-100'}`}>
            {/* Header / Kernel Identity */}
            {!hideHeader && (
                <div className="flex items-center gap-3 bg-black/40 backdrop-blur-md p-3 rounded-lg border border-white/5">
                    <div className={`w-2 h-2 rounded-full animate-pulse ${getStatusColor().replace('text-', 'bg-')}`} />
                    <span className="font-mono text-xs text-white/60 tracking-widest">MAX KERNEL v4.1</span>
                    <span className={`font-mono text-xs font-bold ${getStatusColor()}`}>{kernelState}</span>
                    <div className="w-px h-3 bg-white/10 mx-1" />
                    <span className="font-mono text-[10px] text-white/40">{new Date().toLocaleTimeString()}</span>
                </div>
            )}

            {/* Telemetry Grid */}
            <div className="grid grid-cols-2 gap-2">
                {/* CPU */}
                <div className="bg-white/[0.02] backdrop-blur-sm p-3 rounded-xl border border-white/5 flex flex-col">
                    <div className="flex items-center gap-1 text-white/30 mb-1">
                        <Cpu size={10} />
                        <span className="text-[9px] font-bold tracking-widest uppercase">CPU</span>
                    </div>
                    <span className="text-lg font-mono text-white/80 font-light">{telemetry?.cpu || 0}<span className="text-[10px] text-white/20 ml-0.5">%</span></span>
                </div>
                
                {/* RAM */}
                <div className="bg-white/[0.02] backdrop-blur-sm p-3 rounded-xl border border-white/5 flex flex-col">
                    <div className="flex items-center gap-1 text-white/30 mb-1">
                        <Server size={10} />
                        <span className="text-[9px] font-bold tracking-widest uppercase">RAM</span>
                    </div>
                    <span className="text-lg font-mono text-white/80 font-light">{telemetry?.ram || 0}<span className="text-[10px] text-white/20 ml-0.5">%</span></span>
                </div>
            </div>

            {/* Security Module */}
            <div className="flex items-center justify-between px-4 py-3 bg-white/[0.02] backdrop-blur-sm rounded-xl border border-white/5">
                <div className="flex items-center gap-2">
                    <Shield size={12} className="text-emerald-500" />
                    <span className="text-[9px] font-bold tracking-widest text-white/30 uppercase">Secure Boot</span>
                </div>
                <span className="text-[9px] font-bold text-emerald-500 tracking-tighter uppercase">Active</span>
            </div>
            
             {/* Agents Summary */}
             <div className="flex flex-col gap-1 px-4 py-3 bg-white/[0.02] backdrop-blur-sm rounded-xl border border-white/5">
                <div className="flex items-center justify-between">
                     <span className="text-[9px] font-bold tracking-widest text-white/30 uppercase">Cognitive Senses</span>
                     <span className="text-[10px] font-mono text-white/80">{Object.keys(agentStatus || {}).length} Active</span>
                </div>
            </div>
        </div>
    );
};

export default SystemPanel;
