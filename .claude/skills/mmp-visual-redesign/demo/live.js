// The Live tab mid-run, without a run. Injected into the page (addScriptTag) by the layout sweep
// and the whole-app capture, then called as mmpDemoLive(). It feeds made-up events through the
// page's own handleLiveEvent(), the same function the SSE stream calls, so what it draws is what
// a real run draws. Nothing is downloaded: no job exists on the server.
//
// The page polls /api/status and would call an idle server's run finished, so the caller must
// answer that route itself with { running: true, current_job_id: 'demo-live' } first
// (MMP_DEMO_STATUS below is the body). The links match seed_demo.py's library.
window.MMP_DEMO_STATUS = {
  running: true, current_job_id: 'demo-live', current_status: 'running', queue: [],
  spotdl: true, deno: true, providers: ['spotify', 'youtube', 'soundcloud'],
  speeds: ['careful', 'balanced', 'fast'], default_speed: 'balanced', output_dir: 'downloads',
  notify_configured: false,
};

window.mmpDemoLive = function mmpDemoLive() {
  const L = {
    late: 'https://open.spotify.com/playlist/37i9demoLateNight01',
    sunday: 'https://open.spotify.com/playlist/37i9demoSundayCof02',
    lofi: 'https://www.youtube.com/playlist?list=PLdemoLofiStudy0004',
    gym: 'https://soundcloud.com/demo-user/sets/gym-rotation',
    finals: 'https://soundcloud.com/demo-user/sets/3am-finals',
  };
  const words = ['Neon Avenue', 'Paper Hearts', 'Velvet Rain', 'Golden Motel', 'Quiet Signals',
    'Hollow Tides', 'Silver Garden', 'Electric Highway', 'Summer Daydream', 'Glass Echoes',
    'Lucky Shadows', 'Slow Parade', 'Wild Window', 'Distant Weather', 'Burning Static',
    'Midnight Satellites (Live)', 'Broken Avenue - Remastered', 'Static Hearts (feat. Juniper Kay)'];
  const tracks = (n, statusOf) => Array.from({ length: n }, (_, i) => ({
    num: i + 1, id: 'demo' + i, key: 'demo' + i, title: words[i % words.length] + (i >= words.length ? ' ' + (i + 1) : ''),
    artists: ['Mara Ellis'], status: statusOf(i), error: '',
  }));

  // Start clean, as attachToJob() does, but without opening an EventSource.
  attachedJobId = 'demo-live';
  resetLiveDOM();
  showAdvice([]);
  liveState = { providers: {}, currentJobId: 'demo-live' };
  globalLog = [];
  setRunStatus('running');

  const ev = [
    { type: 'job.started', links: { spotify: [L.late, L.sunday], youtube: [L.lofi], soundcloud: [L.gym, L.finals] }, speed: 'balanced' },
    { type: 'log', message: '✅ Resolved 5 playlists (3 providers)' },
    // Late Night Drive: already complete.
    { type: 'link.started', provider: 'spotify', link: L.late, name: 'Late Night Drive', total_tracks: 42 },
    { type: 'link.metadata', provider: 'spotify', link: L.late, tracks: tracks(42, () => 'downloaded') },
    { type: 'link.complete', provider: 'spotify', link: L.late, name: 'Late Night Drive', code: 0 },
    // Sunday Morning Coffee: downloading track 9 of 18, one failure so far.
    { type: 'link.started', provider: 'spotify', link: L.sunday, name: 'Sunday Morning Coffee', total_tracks: 18 },
    { type: 'link.metadata', provider: 'spotify', link: L.sunday, tracks: tracks(18, i => (i < 8 ? 'downloaded' : 'pending')) },
    { type: 'track.progress', provider: 'spotify', link: L.sunday, event: 'track_failed', index: 4, error: 'No YouTube result close enough to this song' },
    { type: 'track.progress', provider: 'spotify', link: L.sunday, event: 'track', current: 9, total: 18 },
    // Lo-fi Study Mix: finished with three gone at the source.
    { type: 'link.started', provider: 'youtube', link: L.lofi, name: 'Lo-fi Study Mix', total_tracks: 60 },
    { type: 'link.metadata', provider: 'youtube', link: L.lofi, tracks: tracks(60, i => ([7, 22, 41].includes(i) ? 'unavailable' : 'downloaded')) },
    { type: 'link.complete', provider: 'youtube', link: L.lofi, name: 'Lo-fi Study Mix', code: 2 },
    // GYM ROTATION: rate-limited mid-playlist, a DRM track found on YouTube instead.
    { type: 'link.started', provider: 'soundcloud', link: L.gym, name: 'GYM ROTATION', total_tracks: 95 },
    { type: 'link.metadata', provider: 'soundcloud', link: L.gym, tracks: tracks(95, i => (i < 61 ? 'downloaded' : 'pending')) },
    { type: 'track.progress', provider: 'soundcloud', link: L.gym, event: 'track_complete', index: 62, title: 'Paper Hearts',
      recovered: true, match: { url: 'https://www.youtube.com/watch?v=demo', title: 'Paper Hearts (Official Audio)', channel: 'Mara Ellis', score: 0.93 } },
    { type: 'track.progress', provider: 'soundcloud', link: L.gym, event: 'track_failed', index: 63, error: 'This video is DRM protected' },
    { type: 'provider.cooldown', provider: 'soundcloud', seconds: 95, rate: 12, reason: 'HTTP 429 from SoundCloud' },
    // The 3am playlist: resolved, waiting for a worker.
    { type: 'link.started', provider: 'soundcloud', link: L.finals, name: 'Songs I Found At 3am While Pretending To Study For Finals (Extended Edition)', total_tracks: 137, queued: true },
    { type: 'log', message: '⏳ soundcloud: cooling down for 1:35 (HTTP 429)' },
  ];
  for (const e of ev) handleLiveEvent(e);
  flushGlobalLog();
  selectTab('live');
};
