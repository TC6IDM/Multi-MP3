// The failed songs round (2026-12-28, #356). Fields: the visual-redesign skill's references/pick-page.md.
// The pictures: scripts/shoot.py, the real app on the made-up demo library with scripts/mock.js drawn over it.
const PAGE = {
  title: 'Multi-MP3: retry a failed song from Live',
  intro: 'You asked for a down arrow on each song with an x: see the matches that were found, pick one, press Retry, and only that song downloads. Three things need your pick before it is built. Each picture is the real Live tab with made-up songs and the option drawn in. Tap a picture to see it large, then use the arrow keys to switch between today and each option.',
  key: 'picks-2026-12-28-failed-songs',
  issues: 'https://github.com/TC6IDM/Multi-MP3/issues/',
  scheme: 'light dark',
  fonts: 'https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,600..700&display=swap',
  theme: {
    bg: 'light-dark(#f8f6f2, #191715)', panel: 'light-dark(#fefdfb, #211f1c)', line: 'light-dark(#dcd8d0, #3b3834)',
    ink: 'light-dark(#2b2723, #efebe4)', dim: 'light-dark(#5b5650, #c4bfb6)', accent: 'light-dark(#1f6f8b, #77d6e2)',
    'accent-ink': 'light-dark(#fbfdfe, #10262c)', body: 'system-ui, "Segoe UI", sans-serif', display: '"Bricolage Grotesque", system-ui, sans-serif',
  },
};

const TABS = [
  { id: 'failed', name: 'Failed songs', lead: 'In every option the best match is already picked, so arrow and Retry are enough. Each match says what is different about it, Listen opens it on YouTube, and you can search again or paste your own link.', items: [
    { id: 'Q1', name: 'Where the matches open (#356)',
      ask: 'You press the down arrow on a failed song. Where do its matches show?',
      today: 'The song says why it failed, and there is nothing to press. Trying one song again is in the Library, and so are its close matches, in another list.',
      views: [{ key: 'open-phone', name: 'Arrow pressed, phone' }, { key: 'open-desk', name: 'Arrow pressed, desktop' }, { key: 'busy-phone', name: 'Retry pressed' },
        { key: 'after-phone', name: 'After it downloaded' }, { key: 'none-phone', name: 'No match found' }, { key: 'open-light', name: 'Phone, light' }],
      options: [
        { key: 'a', name: 'Under the song', pick: true, text: 'The song opens where it is, and its matches are right under it. After Retry the x turns into a tick in the same place.' },
        { key: 'b', name: 'In a window', text: 'A window with only this song. Its arrows go to the next failed song, and after a download it moves on by itself, so you can go through all of them in one go.' },
      ],
      extra: { name: 'How many matches', options: ['3', '5', '10'], pick: '5' },
      why: 'It is what you described, and you keep seeing the song and the playlist it belongs to.',
      risk: 'A: five matches fill most of a phone screen, so with many failed songs you scroll a lot. B: it covers the run, and moving on by itself can surprise you.' },
    { id: 'Q2', name: 'Finding the failed songs (#356)',
      ask: 'In a long playlist the songs with an x are far down: here they are numbers 27, 63 and 88 of 95. How do you get to them?',
      today: 'You scroll through the whole list and look for an x.',
      views: [{ key: 'x-phone', name: 'Phone' }, { key: 'on-phone', name: 'B with the button pressed' }, { key: 'x-desk', name: 'Desktop' }],
      options: [
        { key: 'a', name: 'Failed songs first', pick: true, text: 'When a playlist is done, its failed songs move to the top of its list. They keep their own number.' },
        { key: 'b', name: 'A button that shows only those', text: 'The list stays in order. “Only the 3 failed” hides the rest, and “All 95 songs” brings them back.' },
      ],
      only: { 'on-phone': ['b'] },
      why: 'Open the playlist and they are there, with nothing to press or look for.',
      risk: 'A: the list is no longer purely in playlist order. B: one more button to know about.' },
    { id: 'Q3', name: 'Retry while the run is still going (#356)',
      ask: 'A song has failed but the run is still downloading others. What does Retry do then?',
      today: 'The app doesn’t download a single song during a run. You wait until the run is over.',
      views: [{ key: 'x-phone', name: 'Phone' }, { key: 'x-desk', name: 'Desktop' }],
      options: [
        { key: 'a', name: 'It gets in line', pick: true, text: 'Pick a match and press Retry: the song waits, and the run downloads it when the other songs of that playlist are done.' },
        { key: 'b', name: 'Only after the run', text: 'You can look at the matches during a run, but Retry works once it is over.' },
      ],
      why: 'You can deal with a failed song the moment you see it, and don’t have to come back later.',
      risk: 'A: more work to build, because the run has to take the song along. B: with a long run you may wait hours.' },
  ] },
];
