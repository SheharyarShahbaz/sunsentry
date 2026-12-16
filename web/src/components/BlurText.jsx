// Word-by-word blur-in headline, after the React Bits "BlurText" component (reactbits.dev, MIT).
import { motion, useReducedMotion } from 'motion/react';

export default function BlurText({ text = '', delay = 90, className = '', as: Tag = 'h1', highlight = [] }) {
  const reduce = useReducedMotion();
  const words = text.split(' ');
  const MotionTag = motion[Tag] ?? motion.h1;
  return (
    <MotionTag className={className} initial="hidden" whileInView="show" viewport={{ once: true }}>
      {words.map((word, i) => (
        <motion.span
          key={`${word}-${i}`}
          className={highlight.includes(word.replace(/[.,]/g, '')) ? 'hl' : undefined}
          style={{ display: 'inline-block', willChange: 'transform, filter, opacity' }}
          variants={{
            hidden: reduce ? { opacity: 1 } : { filter: 'blur(12px)', opacity: 0, y: -40 },
            show: reduce
              ? { opacity: 1 }
              : {
                  filter: ['blur(12px)', 'blur(5px)', 'blur(0px)'],
                  opacity: [0, 0.5, 1],
                  y: [-40, 5, 0],
                  transition: { duration: 0.7, delay: (i * delay) / 1000, ease: 'easeOut' },
                },
          }}
        >
          {word}
          {i < words.length - 1 ? ' ' : ''}
        </motion.span>
      ))}
    </MotionTag>
  );
}
