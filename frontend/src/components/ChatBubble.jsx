import React, { useMemo } from 'react';
import { motion } from 'framer-motion';
import { Bot, User as UserIcon } from 'lucide-react';

const ChatBubble = ({ message, sender, timestamp }) => {
    const isMaya = sender === 'max' || sender === 'assistant' || sender === 'maya';

    const words = useMemo(() => message.split(' '), [message]);

    const containerVariants = {
        hidden: { opacity: 0, y: 15 },
        visible: {
            opacity: 1,
            y: 0,
            transition: { duration: 0.6, ease: [0.22, 1, 0.36, 1] }
        }
    };

    const wordVariants = {
        hidden: { opacity: 0, filter: 'blur(4px)' },
        visible: (i) => ({
            opacity: 1,
            filter: 'blur(0px)',
            transition: { delay: i * 0.05, duration: 0.4 }
        })
    };

    return (
        <motion.div
            variants={containerVariants}
            initial="hidden"
            animate="visible"
            className={`flex w-full mb-8 ${isMaya ? 'justify-start' : 'justify-end'}`}
        >
            <div className={`flex max-w-[85%] sm:max-w-md lg:max-w-lg gap-4 ${isMaya ? 'flex-row' : 'flex-row-reverse'}`}>
                {/* Avatar */}
                <div className={`mt-1 flex-shrink-0 w-10 h-10 rounded-2xl flex items-center justify-center backdrop-blur-3xl border ${isMaya ? 'bg-max-cyan/10 border-max-cyan/20 text-max-cyan shadow-[0_0_20px_rgba(0,210,255,0.1)]' : 'bg-max-purple/10 border-max-purple/20 text-max-purple shadow-[0_0_20px_rgba(157,80,187,0.1)]'}`}>
                    {isMaya ? <Bot size={18} /> : <UserIcon size={18} />}
                </div>

                {/* Bubble */}
                <div className={`relative px-6 py-5 rounded-3xl glass-card transition-all duration-500 overflow-hidden ${isMaya ? 'rounded-tl-none border-l-max-cyan/30' : 'bg-white/10 rounded-tr-none border-r-max-purple/30 group'}`}>
                    {/* Subtle Glow Overlay */}
                    <div className="absolute inset-0 bg-gradient-to-br from-white/5 to-transparent pointer-events-none" />

                    <div className="flex flex-col gap-2 relative z-10">
                        <div className="text-gray-100 leading-relaxed font-inter text-[15px] md:text-base">
                            {isMaya ? (
                                <div className="inline">
                                    {words.map((word, i) => (
                                        <motion.span
                                            key={i}
                                            custom={i}
                                            initial="hidden"
                                            animate="visible"
                                            variants={wordVariants}
                                            className="inline-block mr-1"
                                        >
                                            {word}
                                        </motion.span>
                                    ))}
                                </div>
                            ) : (
                                message
                            )}
                        </div>

                        <div className={`text-[10px] font-bold uppercase tracking-[0.2em] opacity-40 mt-1 ${isMaya ? 'text-left' : 'text-right'}`}>
                            {timestamp}
                        </div>
                    </div>
                </div>
            </div>
        </motion.div>
    );
};

export default ChatBubble;
