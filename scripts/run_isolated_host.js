// Load this function in the host's tool runtime. It requires the genuine native
// web tool and a command runner on the machine that holds the campaign.
(async function runIsolatedHost(tools, options) {
  const { run, workdir, weekly, readWeekly, onProgress, limit = weekly ? 4 : 2, maxPacketBytes = 24576,
    tokenBudget, model, ids = [] } = options;
  if (weekly && (!Number.isInteger(weekly.baseline) || !Number.isInteger(weekly.ceiling)
      || weekly.baseline < 0 || weekly.ceiling > 100 || weekly.ceiling <= weekly.baseline
      || !Number.isFinite(weekly.resetsAt))) {
    throw new Error("Continuous traversal requires an authorized weekly window.");
  }
  const quote = (value) => "'" + String(value).replaceAll("'", "''") + "'";
  const limits = ["--max-packet-bytes", maxPacketBytes];
  if (tokenBudget !== undefined) limits.push("--token-budget", tokenBudget);
  if (model) limits.push("--model", model);
  const allowedIds = (selected) => selected.length ? ["--ids", ...selected] : [];
  async function command(phase, selected = [], extra = [], actionLimit = limit) {
    const args = ["-m", "search_domain.isolated_host", phase, run, "--limit", actionLimit,
      ...limits, ...allowedIds(selected), ...extra];
    let result = await tools.exec_command({
      cmd: "python " + args.map(quote).join(" "), workdir, max_output_tokens: 3000
    });
    const output = [result.output];
    while (result.session_id !== undefined && result.session_id !== null) {
      result = await tools.write_stdin({session_id: result.session_id, chars: "", yield_time_ms: 1000});
      output.push(result.output);
    }
    const stdout = output.join("").trim();
    if (result.exit_code !== 0) throw new Error(stdout);
    const jsonLine = stdout.split(/\r?\n/).findLast((line) => line.trimStart().startsWith("{"));
    if (!jsonLine) throw new Error(stdout || `The ${phase} command produced no JSON status.`);
    return JSON.parse(jsonLine);
  }
  async function fetch(action) {
    let result = null, transportError = false;
    try {
      result = await tools.mcp__codex_apps__search_service_web_run(action.tool_input);
    } catch {
      transportError = true;
    }
    const receipt = JSON.stringify({
      protocol: "isolated-native-web-v1", tool_input: action.tool_input, tool_response: result,
      ...(transportError ? {transport_exception: transportError} : {}),
    }, null, 2);
    const lines = receipt.split("\n").map((line) => "+" + line).join("\n");
    await tools.apply_patch("*** Begin Patch\n*** Add File: " +
      action.raw.replaceAll("\\", "/") + "\n" + lines + "\n*** End Patch");
  }
  let observed;
  async function weeklySnapshot(useNative = false) {
    let timeout;
    try {
      const read = readWeekly ? readWeekly() : useNative ? command("weekly-usage") : tools.mcp__codex_app__get_usage_limits({}).then(result => {
        const value = JSON.parse(result.content.find(item => item.type === "text").text);
        if (value.ordinaryUsageAllowed === false) return {blocked: true};
        return value.ordinaryUsageAllowed ? value.rateLimitsByLimitId?.codex?.primary : null;
      });
      return await Promise.race([read, new Promise(resolve => {
        timeout = setTimeout(() => resolve(null), 25000);
      })]);
    } catch {
      return null;
    } finally {
      clearTimeout(timeout);
    }
  }
  let preferNativeMeter = false;
  async function meter() {
    for (let attempt = 0; attempt < 3; attempt++) {
      const native = preferNativeMeter ? attempt !== 1 : attempt === 1;
      const snapshot = await weeklySnapshot(native);
      if (snapshot?.blocked) return "weekly_budget_paused";
      if (snapshot?.windowDurationMins !== 10080 || !Number.isInteger(snapshot.usedPercent)
          || snapshot.usedPercent < 0 || snapshot.usedPercent > 100 || !Number.isFinite(snapshot.resetsAt)
          || Math.abs(snapshot.resetsAt - weekly.resetsAt) > 120) continue;
      preferNativeMeter = native;
      observed = Math.max(observed ?? weekly.baseline, snapshot.usedPercent);
      return observed >= weekly.ceiling ? "weekly_budget_paused" : null;
    }
    return "quota_unavailable";
  }
  function hostStatus(prepared) {
    const resumable = ["frontier_review_required", "boundary_audit_pending", "boundary_yield_verified",
      "paused_by_user", "shared_search_pending"];
    return resumable.includes(prepared.stop_reason) ? prepared.stop_reason : "host_interrupted";
  }
  const rounds = [];
  let batchesCompleted = 0, toolCalls = 0;
  async function report(phase, result) {
    const usage = await command("usage");
    const update = {phase, batchesCompleted, toolCalls, weeklyObserved: observed, usage, ...result};
    if (onProgress) await onProgress(update);
    return usage;
  }
  let error, status = "checkpoint_saved", lastEmptyProgress;
  let usage;
  const nearCeiling = () => weekly && weekly.ceiling - observed === 1;
  try {
    if (weekly) {
      await command("enable");
      await command("checkpoint", [], ["--host-status", "running", "--weekly-baseline", weekly.baseline,
        "--weekly-ceiling", weekly.ceiling]);
    }
    usage = await report("baseline");
    for (let batch = 0; weekly || batch === 0; batch++) {
      const gate = weekly ? await meter() : null;
      if (gate) { status = gate; break; }
      const selected = batch === 0 ? ids : [];
      const actionLimit = nearCeiling() && selected.length <= 1 ? 1 : limit;
      const prepared = await command("prepare", selected, [], actionLimit);
      if (!prepared.actions.length) {
        rounds.push(prepared);
        if (weekly && prepared.stop_reason === "time_slice_exhausted" && prepared.progress !== lastEmptyProgress) {
          lastEmptyProgress = prepared.progress;
          continue;
        }
        status = hostStatus(prepared);
        break;
      }
      lastEmptyProgress = undefined;
      const dispatch = weekly ? await meter() : null;
      if (dispatch) { status = dispatch; break; }
      const actions = nearCeiling() ? prepared.actions.slice(0, 1) : prepared.actions;
      const fetches = await Promise.allSettled(actions.map(action => {
        if (!action.tool_input || action.fetched) return;
        toolCalls++;
        return fetch(action);
      }));
      const ready = actions.filter((_, index) => fetches[index].status === "fulfilled");
      const rejected = fetches.find(result => result.status === "rejected");
      if (!ready.length) throw rejected.reason;
      const beforeFinish = weekly ? await meter() : null;
      if (beforeFinish) { status = beforeFinish; break; }
      const finishable = nearCeiling() ? ready.slice(0, 1) : ready;
      const applied = await command("finish", finishable.map(action => action.id));
      rounds.push(applied);
      batchesCompleted++;
      usage = await report("batch", {applied});
      if (rejected) throw rejected.reason;
      if (!weekly && Object.keys(applied.failed).length) break;
    }
  } catch (failure) {
    error = String(failure);
    status = "host_interrupted";
  }
  let settlement;
  if (weekly) {
    settlement = await command("settle");
    usage = await report("checkpoint", {status});
    const budget = ["--weekly-baseline", weekly.baseline, "--weekly-ceiling", weekly.ceiling];
    if (observed !== undefined) budget.push("--weekly-observed", observed);
    await command("checkpoint", [], ["--host-status", status, ...budget]);
  }
  const summary = await command("publish");
  return {rounds, summary, status, usage, toolCalls, settlement, ...(error ? {error} : {})};
})
