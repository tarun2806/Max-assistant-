import React from 'react';
import { motion } from 'framer-motion';

const Waveform = ({ isActive }) => {
    const bars = Array.from({ length: 24 });

    const [barData] = React.useState(() =>
        bars.map((_, i) => ({
            factor: 1 - Math.abs(i - 12) / 12,
            duration: 0.3 + Math.random() * 0.3,
        }))
    );

    return (
        <div className="flex items-center justify-center gap-[2px] h-8 w-full max-w-xs mx-auto">
            {bars.map((_, i) => (
                <motion.div
                    key={i}
                    animate={isActive ? {
                        height: [2, 6 + barData[i].factor * 20, 2],
                        opacity: [0.3, 0.8, 0.3],
                    } : { height: 2, opacity: 0.15 }}
                    transition={{
                        duration: barData[i].duration,
                        repeat: Infinity,
                        ease: "easeInOut"
                    }}
                    className="w-[2px] rounded-full bg-gradient-to-t from-max-cyan via-max-purple to-max-cyan"
                />
            ))}
        </div>
    );
};

export default Waveform;
