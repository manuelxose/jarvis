import { Fragment } from 'react'
import styles from './Wordmark.module.css'

const WORDS = ['Just', 'A', 'Rather', 'Very', 'Intelligent', 'System']

/** The initials with the words they stand for. Letters ignite in order, then a light passes over them. */
export function Wordmark() {
  return (
    <div className={styles.wordmark} role="img" aria-label="J.A.R.V.I.S., Just A Rather Very Intelligent System">
      <div className={styles.letters} aria-hidden="true">
        {WORDS.map((word, i) => <span key={i} style={{ animationDelay: `${1200 + i * 130}ms` }}>{word[0]}<i>.</i></span>)}
      </div>
      <div className={styles.words} aria-hidden="true">
        {WORDS.map((word, i) => <Fragment key={i}><b>{word[0]}</b>{word.slice(1)} </Fragment>)}
      </div>
    </div>
  )
}
