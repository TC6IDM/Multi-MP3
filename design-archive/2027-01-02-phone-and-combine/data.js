// Three screens in one round (2027-01-02): #390, #387 and #394. Fields: the visual-redesign skill's references/pick-page.md.
// The pictures: scripts/shoot.py, the real app on the made-up demo library with scripts/mock.js drawn over it.
const PAGE = {
  title: 'Multi-MP3: updating by itself, combining, and doubles',
  intro: 'Six things to pick for three features that are not built yet. Each picture is the real app with made-up songs and a made-up phone, with the option drawn in. The iPhone page in them is the one you picked. Tap a picture to see it large, then use the arrow keys to switch between the options.',
  key: 'picks-2027-01-02-phone-and-combine',
  issues: 'https://github.com/TC6IDM/Multi-MP3/issues/',
  scheme: 'light dark',
  fonts: 'https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,600..700&display=swap',
  theme: {
    bg: 'light-dark(#f8f6f2, #191715)', panel: 'light-dark(#fefdfb, #211f1c)', line: 'light-dark(#dcd8d0, #3b3834)',
    ink: 'light-dark(#2b2723, #efebe4)', dim: 'light-dark(#5b5650, #c4bfb6)', accent: 'light-dark(#1f6f8b, #77d6e2)',
    'accent-ink': 'light-dark(#fbfdfe, #10262c)', body: 'system-ui, "Segoe UI", sans-serif', display: '"Bricolage Grotesque", system-ui, sans-serif',
  },
};

const DESK_AND_NARROW = [{ key: 'x-desk', name: 'Desktop' }, { key: 'x-phone', name: 'Narrow' }];
const TABS = [
  { id: 'plugged', name: 'When plugged in', lead: 'You plug the iPhone in and the new songs go over by themselves. It is off until you switch it on, for each iPhone. It waits while a download is running or CopyTrans is open, and it never deletes a song without your yes.', items: [
    { id: 'P1', name: 'Where the switch is (#390)', skip: true, ask: 'Where do you switch it on?', views: DESK_AND_NARROW,
      options: [
        { key: 'a', name: 'On the iPhone page', pick: true, text: 'Right above the playlists it is about, under the bar that shows the room.' },
        { key: 'b', name: 'On System', text: 'A block of its own, with the other settings you touch once.' },
      ],
      why: 'The ticks under it are what it will send, so you see both at once.',
      risk: 'A: pushes the list of playlists down a little. B: easy to forget it exists.' },
    { id: 'P2', name: 'How it tells you (#390)', skip: true, ask: 'How do you hear that it is done, or that it has a question?',
      views: [{ key: 'done-desk', name: 'It is done' }, { key: 'ask-desk', name: 'Songs left a playlist' }],
      options: [
        { key: 'a', name: 'A message by the clock', pick: true, text: 'Windows or the Mac shows a short message. When songs left a playlist, clicking it opens the iPhone page, where you choose.' },
        { key: 'b', name: 'Only on the iPhone page', text: 'No message. You see what happened the next time you open the page, and the question waits there.' },
      ],
      why: 'You know when you can unplug it without opening anything.',
      risk: 'A: one more message on your screen each time. B: you can’t tell when it is done unless you look. With A, the line from B is on the page too.' },
  ] },
  { id: 'combine', name: 'Combining playlists', lead: 'Several playlists, from any service, download as one: one folder, one numbering, one playlist on the iPhone. A song that is in two of them is kept once. Take apart gives each playlist its own folder back, without downloading again.', items: [
    { id: 'C1', name: 'How you combine them (#387)', skip: true, ask: 'How do you choose the playlists, their order and the name?', views: DESK_AND_NARROW,
      options: [
        { key: 'a', name: 'In a window', pick: true, text: 'Combine opens a window with a name and all your playlists. They go in the order you tick them.' },
        { key: 'b', name: 'In the list itself', text: 'Combine turns the switches into numbers. Press the playlists in the order you want, and give it a name at the bottom.' },
      ],
      why: 'Groups already works this way, and everything about it is in one place.',
      risk: 'A: shows no covers. B: shows covers and how far each one is, but on a narrow screen you scroll a lot.' },
    { id: 'C2', name: 'How it looks on Links (#387)', skip: true, ask: 'What do you see on Links once they are combined?', views: DESK_AND_NARROW,
      options: [
        { key: 'a', name: 'One line that opens', pick: true, text: 'One playlist with one switch and one Run. Open it to see what is in it, change it or take it apart.' },
        { key: 'b', name: 'A heading over its playlists', text: 'The playlists stay as they are, under the new name, each with its own switch and Run.' },
      ],
      why: 'It is one playlist from then on, so it looks like one, and the list gets shorter.',
      risk: 'A: to switch off one playlist inside it, you open it and press Change. B: takes more room than before, and one Run fills only a part of the folder.' },
    { id: 'C3', name: 'How you see where a song is from (#387)', skip: true, ask: 'On the page of the combined playlist, how do you see where a song comes from?', views: DESK_AND_NARROW,
      options: [
        { key: 'a', name: 'A heading for each playlist', pick: true, text: 'The songs stand under the name of the playlist they came from. The numbers go on through all of them.' },
        { key: 'b', name: 'A logo on each song', text: 'One list without breaks, with the logo of the service behind each song.' },
      ],
      why: 'It names the playlist, also when two of them are from the same service.',
      risk: 'A: breaks up the list. B: two Spotify playlists look the same.' },
  ] },
  { id: 'doubles', name: 'Songs on it twice', lead: 'CopyTrans put a song on the iPhone once for every playlist it is in. This keeps one copy, puts it in all of those playlists and deletes the others. When it isn’t sure that two songs are the same, both stay.', items: [
    { id: 'D1', name: 'How you clean them up (#394)', skip: true, ask: 'What do you see before the extra copies are deleted?', views: DESK_AND_NARROW,
      options: [
        { key: 'a', name: 'A list to go through', pick: true, text: 'Every song with its copies, the playlists they are in and the plays that are lost. Untick what you want to leave alone.' },
        { key: 'b', name: 'One question', text: 'A line on the iPhone page says how many there are. Tidy up asks once, for all of them. The list is there if you open it.' },
      ],
      why: 'Deleting can’t be undone on the phone, so you can see each song first.',
      risk: 'A: a long list, though every song is ticked already. B: it is all or nothing.' },
  ] },
];
