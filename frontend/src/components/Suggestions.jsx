import React from 'react';
import { motion } from 'framer-motion';
import { Sparkles, Compass, Lightbulb, Zap } from 'lucide-react';

const SUGGESTIONS = [
    { text: "What time is it?", icon: <Compass size={12} /> },
    { text: "Tell me a joke", icon: <Sparkles size={12} /> },
    { text: "Who are you?", icon: <Lightbulb size={12} /> },
    { text: "What's my CPU usage?", icon: <Zap size={12} /> },
];

const Suggestions = ({ onSelect, show = true }) => {
    return (
        <div className="flex flex-wrap items-center justify-center gap-2">
            {SUGGESTIONS.map((suggestion, i) => (
                <motion.button
                    key={i}
                    initial={{ opacity: 0, y: 10 }}
                    animate={show ? { opacity: 1, y: 0 } : { opacity: 0, y: 10 }}
                    transition={{ delay: i * 0.05, duration: 0.3 }}
                    whileHover={{ scale: 1.03, backgroundColor: 'rgba(255,255,255,0.1)' }}
                    whileTap={{ scale: 0.97 }}
                    onClick={() => onSelect(suggestion.text)}
                    className="flex items-center gap-2 px-3 py-2 rounded-full bg-white/5 backdrop-blur-md text-[11px] font-medium text-white/60 hover:text-white border border-white/10 transition-all"
                >
                    <span className="text-max-cyan">{suggestion.icon}</span>
                    {suggestion.text}
                </motion.button>
            ))}
        </div>
    );
};

export default Suggestions;
