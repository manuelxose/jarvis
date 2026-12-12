import { useLayoutEffect, type RefObject } from 'react'
import gsap from 'gsap'
import { ScrambleTextPlugin } from 'gsap/ScrambleTextPlugin'

gsap.registerPlugin(ScrambleTextPlugin)

/** Every animation obeys Appearance: none with reduced motion, timed by the speed control, sized by the intensity control. */
export function motion() {
  const root = document.documentElement, css = getComputedStyle(root)
  const amount = css.getPropertyValue('--holo-motion')
  return {
    off: 'reducedMotion' in root.dataset || matchMedia('(prefers-reduced-motion: reduce)').matches || amount.trim() === '0',
    speed: Number(css.getPropertyValue('--holo-speed')) || 1,
    amount: amount.trim() === '' ? 1 : Number(amount) || 0,
  }
}

/**
 * Assembles a view when it mounts or `key` changes: each part flies in from the side of the container it sits on.
 * Parts are the elements matching `selector`; without animation they are simply there.
 */
export function useAssemble(ref: RefObject<HTMLElement | null>, selector = '[data-assemble]', key: unknown = null) {
  useLayoutEffect(() => {
    const box = ref.current
    const parts = box ? [...box.querySelectorAll<HTMLElement>(selector)] : []
    const { off, speed, amount } = motion()
    if (!box || off || !parts.length) return
    const frame = box.getBoundingClientRect(), middle = frame.left + frame.width / 2
    const side = (el: HTMLElement) => {
      const at = el.getBoundingClientRect(), offset = at.left + at.width / 2 - middle
      return Math.abs(offset) < frame.width * 0.12 ? 0 : Math.sign(offset)
    }
    const sides = parts.map(side)
    const tween = gsap.from(parts, {
      opacity: 0, x: i => sides[i]! * 56 * amount, y: i => (sides[i] ? 0 : 28 * amount), scale: 0.97,
      duration: 0.75 / speed, stagger: 0.06 / speed, ease: 'power3.out', clearProps: 'opacity,transform',
    })
    return () => { tween.kill(); gsap.set(parts, { clearProps: 'opacity,transform' }) }
  }, [ref, selector, key])
}

// Standby (useJarvisEvents): a readout that changes every sample is written at once, so GSAP's ticker can sleep.
const standby = () => document.documentElement.hasAttribute('data-standby')

/** Writes a readout as if it were being decoded. The element's text belongs to this function, not to React. */
export function decode(el: HTMLElement | null, text: string) {
  if (!el) return
  const { off, speed } = motion()
  gsap.killTweensOf(el)
  // A number that only ticks is just written: decoding every sample kept the window repainting.
  const shape = (s: string) => s.replace(/\d/g, '0')
  if (off || standby() || shape(el.textContent ?? '') === shape(text)) { el.textContent = text; return }
  gsap.to(el, { duration: 0.7 / speed, ease: 'none', scrambleText: { text, chars: 'upperCase', speed: 0.5 } })
}

/** Moves a numeric SVG attribute to a new value; at once when motion is off. */
export function sweep(el: Element | null, attribute: string, value: number) {
  if (!el) return
  const { off, speed } = motion()
  gsap.killTweensOf(el)
  if (off || standby()) el.setAttribute(attribute, String(value))
  else gsap.to(el, { attr: { [attribute]: value }, duration: 1 / speed, ease: 'steps(12)' })
}

export { gsap }
