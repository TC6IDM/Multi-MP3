// The iPhone page round (2027-01-01, #395). Fields: the visual-redesign skill's references/pick-page.md.
// The pictures: scripts/shoot.py, the real app on the made-up demo library with scripts/mock.js drawn over it.
const PAGE = {
  title: 'Multi-MP3: the iPhone page',
  intro: 'You asked for a page that shows the iPhone: everything that is on it, playlists to tick on and off, and one Sync button. Three things need your pick before it is built. Each picture is the real app with made-up songs and a made-up phone, with the option drawn in. Tap a picture to see it large, then use the arrow keys to switch between the options. In all of them, music you put on the phone another way is only shown, never changed.',
  key: 'picks-2027-01-01-iphone-page',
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
  { id: 'iphone', name: 'iPhone page', lead: 'In every option the page is a new tab beside Library, your ticks are remembered, and the bar at the bottom says what a Sync would do before you press it. On a narrow screen six tabs no longer fit, so the row of tabs scrolls sideways.', items: [
    { id: 'Q1', name: 'How you choose playlists (#395)', skip: true,
      ask: 'How should the page show what is on the iPhone and what goes on it?',
      views: [{ key: 'plan-phone', name: 'Choosing, narrow' }, { key: 'plan-desk', name: 'Choosing, desktop' }, { key: 'sync-phone', name: 'While it syncs, narrow' },
        { key: 'sync-desk', name: 'While it syncs, desktop' }, { key: 'off-phone', name: 'No iPhone plugged in' }, { key: 'plan-light', name: 'Desktop, light' }],
      options: [
        { key: 'a', name: 'One list with ticks', pick: true, text: 'Every playlist in one list: what is on the iPhone first, the rest under it. Tick what you want on it. Each line says what a Sync would do.' },
        { key: 'b', name: 'Two sides', text: 'The iPhone on one side and this computer on the other. Add and Take off move a playlist across, and Undo puts it back. On a narrow screen the two are under each other.' },
        { key: 'c', name: 'Covers', text: 'Tap the covers you want on the iPhone. A bar at the top shows how much room they take and how much is left.' },
      ],
      why: 'It is the closest to what you described, and the quickest to read with 50 playlists.',
      risk: 'A: the plainest of the three. B: no ticks, and a playlist jumps to the other side when you press. C: shows the fewest playlists at once, and one without a cover is only a grey square. If you like A with the room bar from C, write that in the note.' },
    { id: 'Q2', name: 'Where you see every song (#395)', skip: true,
      ask: 'Where do you see all the songs that are on the iPhone?',
      views: [{ key: 'songs-phone', name: 'Narrow' }, { key: 'songs-desk', name: 'Desktop' }],
      options: [
        { key: 'a', name: 'A Songs view', pick: true, text: 'Switch from Playlists to Songs for one list of everything on the iPhone, with a search, and which playlists each song is in. You can also show only what didn’t come from Multi-MP3.' },
        { key: 'b', name: 'Inside each playlist', text: 'Open a playlist to see its songs under it. Songs in no playlist have a line of their own at the end.' },
      ],
      why: 'You find a song without knowing its playlist, and you see songs that are in two of them.',
      risk: 'A: one more thing to press. B: a song in three playlists is shown three times, and a big playlist pushes the rest far down.' },
    { id: 'Q3', name: 'What Sync does when you press it (#395)', skip: true,
      ask: 'Does Sync start at once, or show a list first?',
      views: [{ key: 'plain-phone', name: 'Only adding songs' }, { key: 'ask-phone', name: 'A playlist comes off' }, { key: 'ask-desk', name: 'A playlist comes off, desktop' }],
      options: [
        { key: 'a', name: 'It starts at once', pick: true, text: 'The bar has already said what will happen. It only asks when a playlist comes off: keep its songs on the iPhone, or delete the ones no other playlist there has.' },
        { key: 'b', name: 'A list first, every time', text: 'Sync opens a list of everything that will change. Nothing goes until you press Sync now.' },
      ],
      why: '“Press sync and it all just goes” is what you asked for, and nothing is deleted without a yes.',
      risk: 'A: a wrong tick starts sending, until you press Stop. B: one more press every time, also when nothing is taken away.' },
  ] },
];
