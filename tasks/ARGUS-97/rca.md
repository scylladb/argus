# ARGUS-97 — Clean resources for xcloud runs

**Date**: 2026-12-01

## Root cause

Both cleanup entry points on the Resources tab build their input from the
backend and the run id alone.

The Jenkins link, `frontend/TestRun/ResourcesInfo.svelte:105`:

```svelte
href="https://jenkins.scylladb.com/view/QA/job/QA-tools/job/hydra-clean-test-resources/parambuild/?test_id={run_id}&backend={backend}"
```

The hydra command, `frontend/Common/RunUtils.js:48-55`, called from
`ResourcesInfo.svelte:44`:

```js
export const buildCleanResourcesCommand = function (backend, regions, runId) {
    ...
    return `hydra clean-resources --backend ${backend} --test-id ${runId}`;
};
```

For `backend=xcloud`, SCT reads the provider from `SCT_XCLOUD_PROVIDER`. The
pipeline sets it from the `xcloud_provider` parameter, which the link leaves
empty, and the command sets nothing. SCT then stops with the error quoted in
`intent.md`:

```
AssertionError: xcloud_provider must be set for xcloud backend
```

The component cannot fill the values because it never receives them.
`TestRun.svelte:443-449` passes `backend`, `run_id` and `regions` only. The
run response holds no provider or environment either. For an xcloud run,
`SCTTestRun.get_run_response` (`argus/backend/plugins/sct/testrun.py:522-523`)
merges `xcloud_details_from_config_params`
(`argus/backend/plugins/sct/resource_setup.py:59-65`) into `cloud_setup`. That
function reads the run's `RunConfigParam` rows, which carry
`sct_config.xcloud_provider` and `sct_config.xcloud_env`, but it returns only
`cluster_type` and `network_type`.

## Approaches

1. **Selected.** Return `xcloud_provider` and `xcloud_env` from
   `xcloud_details_from_config_params`, next to `cluster_type` and
   `network_type`. `get_run_response` already reads the rows for xcloud runs,
   so the fix costs no extra query. `TestRun.svelte` passes the two values to
   `ResourcesInfo`, which appends them to the Jenkins link and prefixes the
   hydra command with `SCT_XCLOUD_PROVIDER` and `SCT_XCLOUD_ENV`. A value that
   SCT sent as `None` is stored as the string `"None"` by
   `ClientService.flatten_config`, and reads as missing. Runs on other
   backends keep today's link and command. The run response gains two fields
   on the xcloud-only part of `cloud_setup`, an additive change on a shape
   that already exists, so the fix stays on the bug fix path. Reason: the data
   is already loaded where it is needed, and the change follows the read-time
   pattern the xcloud details already use.
2. Store the provider and the environment on the `cloudsetupdetails` UDT at
   run submission. Costs a UDT change, which coodie does not apply by itself,
   so it needs a hand-run migration and leaves old runs without the values.
   Rejected for the same reason the cluster and network types were kept out
   of the UDT.
3. Let the frontend fetch the run's config params from a separate request when
   the Resources tab opens. Costs a second request and a second place that
   parses `sct_config` rows. Rejected: the run response already carries the
   parsed xcloud details.

## Regression test

- `argus/backend/tests/sct_api/test_resource_setup.py`: the existing
  `xcloud_details_from_config_params` cases expect `xcloud_provider` and
  `xcloud_env`, and a new case shows that a stored `"None"` reads as `None`.
  They fail before the fix, since the function returns two keys only.
- `argus/backend/tests/sct_api/test_sct_api.py`,
  `test_xcloud_details_are_built_from_run_config_params_at_read_time`: the
  run response of a submitted xcloud run carries `xcloud_provider` and
  `xcloud_env`.
- `frontend/Common/RunUtils.test.js`, `buildCleanResourcesCommand`: an xcloud
  run gets `SCT_XCLOUD_PROVIDER` and `SCT_XCLOUD_ENV` in the command.
- `frontend/TestRun/ResourcesInfo.test.ts`: the Jenkins link of an xcloud run
  carries `xcloud_provider` and `xcloud_env`, and the link of an aws run
  stays as it is.

## Risks

| Risk | Response |
|---|---|
| An xcloud run whose `sct_config` never arrived has no provider, so its cleanup still fails | Out of scope in `intent.md`. The link and the command omit the empty values, and SCT reports the missing provider as before |
| The values reach a URL and a shell command copied to the clipboard | Encode the URL parameters. The command quotes each value, as it does for the regions |
