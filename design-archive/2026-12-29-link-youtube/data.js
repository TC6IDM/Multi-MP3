// The YouTube account round (2026-12-29, #367). Fields: the visual-redesign skill's references/pick-page.md.
// The pictures: scripts/shoot.py, the real app on the made-up demo library with scripts/mock.js drawn over it.
const PAGE = {
  title: 'Multi-MP3: link a YouTube account',
  intro: 'You asked for an easy way to link a YouTube account: sign in, and the app takes the cookies by itself. It opens a separate browser window, you sign in and close it, and the app keeps only the YouTube sign-in. Three things need your pick before it is built. Each picture is the real app with made-up songs and the option drawn in. Tap a picture to see it large, then use the arrow keys to switch between today and each option.',
  key: 'picks-2026-12-29-link-youtube',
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
  { id: 'youtube', name: 'YouTube account', lead: 'In every option you can also use a cookies.txt file, unlink with one button, and see it on System when the sign-in stops working.', items: [
    { id: 'Q1', name: 'Where you link it (#367)',
      ask: 'How should linking look on the System tab?',
      today: 'System has nothing about YouTube accounts. You can only set a cookie file by hand in the .env file.',
      views: [{ key: 'off-phone', name: 'Not linked, phone' }, { key: 'ask-phone', name: 'B after pressing Link' }, { key: 'wait-phone', name: 'While you sign in' },
        { key: 'linked-phone', name: 'Linked' }, { key: 'broken-phone', name: 'Sign-in stopped working' }, { key: 'off-desk', name: 'Not linked, desktop' },
        { key: 'wait-desk', name: 'While you sign in, desktop' }, { key: 'off-light', name: 'Phone, light' }],
      options: [
        { key: 'a', name: 'On the page', pick: true, text: 'System says what it is for and to use a spare account. Press Link YouTube, and the steps appear in the same place while the sign-in window is open.' },
        { key: 'b', name: 'In a pop-up', text: 'System has one line and a button. The explanation, the advice and the steps are in a pop-up, one after the other.' },
      ],
      only: { 'ask-phone': ['b'] },
      why: 'You read about the spare account before you press anything, and there is one step less.',
      risk: 'A: it takes more room on System until you link. B: one more press, and a pop-up on top of the page while another window is open too.' },
    { id: 'Q2', name: 'When YouTube refuses during a download (#367)',
      ask: 'Songs fail because YouTube refuses your connection. Where does the app offer to link an account?',
      today: 'Each song says that YouTube refuses the connection. Nothing says what you can do about it.',
      views: [{ key: 'run-phone', name: 'While it downloads' }, { key: 'end-phone', name: 'After it finished' }, { key: 'end-desk', name: 'After it finished, desktop' }],
      options: [
        { key: 'a', name: 'At the top of Live, at once', pick: true, text: 'The first refusal puts a notice with a Link YouTube button at the top of Live. It stays there after the run.' },
        { key: 'b', name: 'When the run is over', text: 'Nothing extra while it downloads. The summary at the end says how many songs YouTube refused, with the button beside Retry failed.' },
      ],
      why: 'You can link while the other services are still downloading, instead of finding out at the end of a long run.',
      risk: 'A: one more yellow box on Live. B: the summary gets four buttons, and in a long run hundreds of songs can fail before you hear of it.' },
    { id: 'Q3', name: 'When the account is used (#367)',
      ask: 'Once an account is linked, should every YouTube song use it?',
      today: 'A cookie file set by hand is used for every song.',
      views: [{ key: 'linked-phone', name: 'Phone' }, { key: 'linked-desk', name: 'Desktop' }],
      options: [
        { key: 'a', name: 'Only when YouTube refuses', pick: true, text: 'Songs download as a guest, as now. When YouTube refuses, or a video has an age limit, the app switches to the account.' },
        { key: 'b', name: 'For every song', text: 'Everything from YouTube downloads as that account from the start.' },
      ],
      why: 'The account is used as little as possible, which makes it less likely that YouTube blocks it.',
      risk: 'A: more work to build, and a few songs are refused first before it switches. B: the account downloads your whole library, so a block is more likely.' },
  ] },
];
