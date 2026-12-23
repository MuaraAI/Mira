import { config, validateConfig } from './config.js';
import { state, logActivity } from './store.js';
import { startDiscordBot, notifyOwner } from './discord.js';
import { runAutoCycle } from './service.js';
import { sleep } from './util.js';

process.on('unhandledRejection', (error) => {
  logActivity(`ERROR | unhandledRejection | ${error?.stack || error}`);
});
process.on('uncaughtException', (error) => {
  logActivity(`ERROR | uncaughtException | ${error?.stack || error}`);
});

async function schedulerLoop() {
  for (;;) {
    if (state.auto) {
      try {
        await runAutoCycle({ notify: (text) => notifyOwner(text) });
      } catch (error) {
        logActivity(`scheduler error: ${error.stack || error.message}`);
      }
    }
    await sleep(config.pollIntervalSec * 1000);
  }
}

validateConfig();

logActivity(`BOT START | discord | auto=${state.auto ? 'ON' : 'OFF'} | interval=${config.pollIntervalSec}s | jendela=${config.classWindowBeforeMin}/${config.classWindowAfterMin} menit | tz=${config.timezone}`);

startDiscordBot().catch((error) => {
  logActivity(`ERROR | discord fatal | ${error.stack || error.message}`);
  process.exit(1);
});
schedulerLoop();
