// The listening round (2026-12-27, #315). Fields: the visual-redesign skill's references/pick-page.md.
// The pictures: scripts/shoot.py, the real app on the made-up demo library with scripts/mock.js drawn over it.
const PAGE = {
  title: 'Multi-MP3: listening on your phone',
  intro: 'You asked to play your whole library from the phone over your home Wi-Fi. Two things need your pick before it is built: where you listen, and how the open player looks. Each picture is the real app on a made-up demo library, with the option drawn in. Tap a picture to see it large, then use the arrow keys to switch between today and each option.',
  key: 'picks-2026-12-27-listen',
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
  { id: 'listen', name: 'Listening', lead: 'In both options of both questions the music goes on while you look around, the search finds songs, and you can jump inside a song.', items: [
    { id: 'Q1', name: 'Where you listen (#315)',
      ask: 'Playing music from the phone needs a place: all playlists, all songs, a search, and a player that stays. Where does it go?',
      today: 'Only a playlist’s own page plays, and the music stops when you leave it. The Library’s search finds playlists, not songs.',
      views: [{ key: 'start-phone', name: 'Phone' }, { key: 'search-phone', name: 'Searching “window”, phone' }, { key: 'start-desk', name: 'Desktop' }, { key: 'start-light', name: 'Phone, light' }],
      options: [
        { key: 'a', name: 'A page for listening', pick: true, text: 'A “Listen” button at the top opens a page with only your covers, a song search and the player. “Downloads” goes back. You can put this page on your Home Screen by itself.' },
        { key: 'b', name: 'In the Library', text: 'No new page: each playlist in the Library gets a play button on its cover, the search there finds songs too, and the player stays at the bottom of every tab.' },
      ],
      why: 'Listening and looking after downloads are different jobs. On a phone, the Library starts with speed, Reset all and filters, and your first playlist is two thirds down the screen.',
      risk: 'A: one more page to know about, and your playlists are then shown in two places. B: Reset sits next to what you tap to play, and searching for a song means scrolling past the Library’s buttons.' },
    { id: 'Q2', name: 'The open player (#315)',
      ask: 'While something plays there is a small bar at the bottom. Tap it and the player opens. How?',
      today: 'A bar that never opens. On a phone it doesn’t say which song is playing, and there is no room to jump inside it.',
      views: [{ key: 'x-phone', name: 'Phone' }, { key: 'x-desk', name: 'Desktop' }, { key: 'x-light', name: 'Phone, light' }],
      options: [
        { key: 'a', name: 'The whole screen', pick: true, text: 'A big cover, the song and artist, a line to jump along, large buttons, and what comes next under it. The arrow at the top closes it.' },
        { key: 'b', name: 'A panel over the page', text: 'The bar grows to a little over half the screen, with the same buttons and what comes next. The page you were on stays visible above it.' },
      ],
      why: 'It works like the music app you know, the buttons are big enough to hit without looking, and on a computer the list gets a side of its own.',
      risk: 'A: it covers the page, so finding another song means closing it first. B: smaller buttons and no big cover, and on a computer the panel hides most of the list you were in.' },
  ] },
];
