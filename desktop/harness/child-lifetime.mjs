// The CLI installs its graceful SIGTERM handler after composing the profile.
// A private IPC pipe also closes if Electron Main crashes, on Windows and macOS.
process.once('disconnect', () => {
  if (process.listenerCount('SIGTERM')) process.emit('SIGTERM');
  else process.exit(0);
});
