import commit from "../.wrangler/commit.js";
import worker from "./index.js";

export default {
  fetch(request, env) {
    return worker.fetch(request, { ...env, WORKER_VERSION: commit });
  },
};
