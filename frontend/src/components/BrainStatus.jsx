import React from 'react';
import { motion } from 'framer-motion';
import { Brain, Activity, Target, ShieldCheck, Cpu } from 'lucide-react';

const BrainStatus = ({ state }) => {
    return (
        <div className="flex flex-col gap-4 w-full sticky top-0">
            <div className="glass-card p-5 space-y-5 border-white/5">
                <div className="flex flex-col gap-1">
                    <h3 className="text-[9px] font-bold uppercase tracking-[0.3em] text-gray-500 flex items-center gap-2">
                        <Brain size={12} className="text-max-cyan" />
                        Neural Context
                    </h3>
                    <div className="h-[1px] w-full bg-gradient-to-r from-max-cyan/30 to-transparent" />
                </div>

                <div className="space-y-4">
                    {/* Sync Progress */}
                    <div className="space-y-2">
                        <div className="flex justify-between text-[10px] font-bold text-gray-400">
                            <span className="flex items-center gap-1 uppercase tracking-wider"><Activity size={10} /> Sync</span>
                            <span className="text-max-cyan">98.4%</span>
                        </div>
                        <div className="h-1 bg-white/5 rounded-full overflow-hidden">
                            <motion.div
                                initial={{ width: 0 }}
                                animate={{ width: '98.4%' }}
                                className="h-full bg-gradient-to-r from-max-cyan to-max-blue rounded-full"
                            />
                        </div>
                    </div>

                    {/* Confidence */}
                    <div className="space-y-2">
                        <div className="flex justify-between text-[10px] font-bold text-gray-400">
                            <span className="flex items-center gap-1 uppercase tracking-wider"><Target size={10} /> Accuracy</span>
                            <span className="text-max-purple uppercase">High</span>
                        </div>
                        <div className="flex gap-1">
                            {[1, 2, 3, 4, 5].map((i) => (
                                <div key={i} className={`h-1 flex-1 rounded-full ${i < 5 ? 'bg-max-purple' : 'bg-white/10'}`} />
                            ))}
                        </div>
                    </div>
                </div>

                {/* Security */}
                <div className="pt-3 border-t border-white/5">
                    <div className="flex items-center justify-between p-2 rounded-xl bg-white/2">
                        <div className="flex flex-col">
                            <span className="text-[8px] uppercase font-bold text-gray-500">Security</span>
                            <span className="text-[9px] font-bold text-white uppercase tracking-wider">Encrypted</span>
                        </div>
                        <ShieldCheck size={14} className="text-green-500/80" />
                    </div>
                </div>
            </div>

            {/* Active Skill */}
            <motion.div
                animate={{ borderLeftColor: state === 'thinking' ? '#00d2ff' : 'rgba(255,255,255,0.1)' }}
                className="glass-card p-4 flex items-center gap-3 border-l-2 border-white/10"
            >
                <div className="w-8 h-8 rounded-lg bg-max-cyan/10 flex items-center justify-center text-max-cyan">
                    <Cpu size={14} className={state === 'thinking' ? 'animate-spin' : ''} />
                </div>
                <div className="flex flex-col">
                    <span className="text-[8px] uppercase font-bold tracking-[0.15em] text-gray-500">Active</span>
                    <span className="text-[10px] font-bold text-white uppercase tracking-wider">
                        {state === 'thinking' ? 'Processing' : 'Idle'}
                    </span>
                </div>
            </motion.div>
        </div>
    );
};

export default BrainStatus;
