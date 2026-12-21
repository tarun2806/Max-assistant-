import React from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Mic } from 'lucide-react';

const MicButton = ({ isListening, onClick }) => {
    return (
        <div className="relative flex-shrink-0">
            {/* Ripple Rings */}
            <AnimatePresence>
                {isListening && (
                    <>
                        <motion.div
                            initial={{ scale: 1, opacity: 0.4 }}
                            animate={{ scale: 2, opacity: 0 }}
                            exit={{ opacity: 0 }}
                            transition={{ duration: 1.5, repeat: Infinity, ease: "easeOut" }}
                            className="absolute inset-0 rounded-full border-2 border-max-cyan/40 pointer-events-none"
                        />
                        <motion.div
                            initial={{ scale: 1, opacity: 0.2 }}
                            animate={{ scale: 1.6, opacity: 0 }}
                            exit={{ opacity: 0 }}
                            transition={{ duration: 1.5, repeat: Infinity, ease: "easeOut", delay: 0.3 }}
                            className="absolute inset-0 rounded-full border border-max-purple/30 pointer-events-none"
                        />
                    </>
                )}
            </AnimatePresence>

            {/* Button */}
            <motion.button
                whileHover={{ scale: 1.1 }}
                whileTap={{ scale: 0.9 }}
                onClick={onClick}
                className={`relative z-10 w-16 h-16 rounded-full flex items-center justify-center transition-all duration-300 glass-card border ${isListening
                        ? 'bg-max-cyan/80 text-white border-max-cyan shadow-[0_0_40px_rgba(0,210,255,0.5)]'
                        : 'text-gray-400 border-white/10 hover:border-white/30'
                    }`}
            >
                <Mic size={24} className={isListening ? 'animate-pulse' : ''} />
            </motion.button>
        </div>
    );
};

export default MicButton;
