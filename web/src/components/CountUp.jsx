// Spring count-up number, after the React Bits "CountUp" component (reactbits.dev, MIT).
import { useEffect, useRef } from 'react';
import { useInView, useMotionValue, useSpring } from 'motion/react';

export default function CountUp({ to, from = 0, duration = 1.6, decimals = 0, suffix = '', prefix = '', className = '' }) {
  const ref = useRef(null);
  const value = useMotionValue(from);
  const damping = 20 + 40 * (1 / duration);
  const stiffness = 100 * (1 / duration);
  const spring = useSpring(value, { damping, stiffness });
  const inView = useInView(ref, { once: true, margin: '0px' });
  const fmt = new Intl.NumberFormat('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });

  useEffect(() => {
    if (ref.current) ref.current.textContent = prefix + fmt.format(from) + suffix;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (inView && to != null) value.set(to);
  }, [inView, to, value]);

  useEffect(
    () =>
      spring.on('change', (latest) => {
        if (ref.current) ref.current.textContent = prefix + fmt.format(latest) + suffix;
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [spring, decimals, prefix, suffix],
  );

  return <span ref={ref} className={className} />;
}
