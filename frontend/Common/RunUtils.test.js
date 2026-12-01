import { describe, it, expect } from "vitest";
import {
    getScyllaPackage,
    getOperatorPackage,
    getOperatorHelmPackage,
    getOperatorHelmRepoPackage,
    getKernelPackage,
    getUpgradedScyllaPackage,
    getRelocatableScyllaPackage,
    extractBuildNumber,
    filterInvestigated,
    filterNotInvestigated,
    createScreenshotUrl,
    runUrl,
    buildCleanResourcesCommand,
    buildCleanResourcesJobUrl,
    buildMonitorCommands,
    buildSshCommands,
    isMonitorResource,
} from "./RunUtils.js";

const samplePackages = [
    { name: "scylla-server", version: "5.2.0" },
    { name: "operator-image", version: "1.0.0" },
    { name: "operator-chart", version: "2.0.0" },
    { name: "operator-helm-repo", version: "3.0.0" },
    { name: "kernel", version: "5.15" },
    { name: "scylla-server-upgraded", version: "5.3.0" },
    { name: "relocatable_pkg", version: "1.0.0" },
];

describe("package finders", () => {
    it("getScyllaPackage finds scylla-server", () => {
        expect(getScyllaPackage(samplePackages)).toEqual({ name: "scylla-server", version: "5.2.0" });
    });

    it("getOperatorPackage finds operator-image", () => {
        expect(getOperatorPackage(samplePackages)).toEqual({ name: "operator-image", version: "1.0.0" });
    });

    it("getOperatorHelmPackage finds operator-chart", () => {
        expect(getOperatorHelmPackage(samplePackages)).toEqual({ name: "operator-chart", version: "2.0.0" });
    });

    it("getOperatorHelmRepoPackage finds operator-helm-repo", () => {
        expect(getOperatorHelmRepoPackage(samplePackages)).toEqual({ name: "operator-helm-repo", version: "3.0.0" });
    });

    it("getKernelPackage finds kernel", () => {
        expect(getKernelPackage(samplePackages)).toEqual({ name: "kernel", version: "5.15" });
    });

    it("getUpgradedScyllaPackage finds scylla-server-upgraded", () => {
        expect(getUpgradedScyllaPackage(samplePackages)).toEqual({ name: "scylla-server-upgraded", version: "5.3.0" });
    });

    it("getRelocatableScyllaPackage finds relocatable_pkg", () => {
        expect(getRelocatableScyllaPackage(samplePackages)).toEqual({ name: "relocatable_pkg", version: "1.0.0" });
    });

    it("returns undefined when package is not in the list", () => {
        expect(getScyllaPackage([])).toBeUndefined();
        expect(getOperatorPackage([{ name: "other", version: "1.0" }])).toBeUndefined();
    });
});

describe("extractBuildNumber", () => {
    it("extracts the build number from a Jenkins-style URL", () => {
        const run = { build_job_url: "https://jenkins.example.com/job/test/42/" };
        expect(extractBuildNumber(run)).toBe("42");
    });

    it("handles URLs with trailing whitespace", () => {
        const run = { build_job_url: "https://jenkins.example.com/job/test/99/  " };
        expect(extractBuildNumber(run)).toBe("99");
    });

    it("returns -1 when build_job_url is falsy", () => {
        expect(extractBuildNumber({ build_job_url: "" })).toBe(-1);
        expect(extractBuildNumber({ build_job_url: null })).toBe(-1);
        expect(extractBuildNumber({ build_job_url: undefined })).toBe(-1);
        expect(extractBuildNumber({})).toBe(-1);
    });
});

describe("filterInvestigated", () => {
    const jobs = [
        { investigation_status: "investigated", status: "failed", start_time: "2024-03-15T10:00:00Z" },
        { investigation_status: "not_investigated", status: "passed", start_time: "2024-03-16T10:00:00Z" },
        { investigation_status: "not_investigated", status: "failed", start_time: "2024-03-17T10:00:00Z" },
        { investigation_status: "investigated", status: "passed", start_time: "2024-03-14T10:00:00Z" },
    ];

    it("includes jobs that are investigated OR passed", () => {
        const result = filterInvestigated(jobs);
        // Jobs 0 (investigated), 1 (passed), 3 (both)
        expect(result).toHaveLength(3);
    });

    it("excludes jobs that are not investigated AND not passed", () => {
        const result = filterInvestigated(jobs);
        const hasUninvestigatedFailed = result.some(
            (j) => j.investigation_status === "not_investigated" && j.status === "failed",
        );
        expect(hasUninvestigatedFailed).toBe(false);
    });

    it("sorts by start_time descending (newest first)", () => {
        const result = filterInvestigated(jobs);
        for (let i = 1; i < result.length; i++) {
            expect(new Date(result[i - 1].start_time).getTime()).toBeGreaterThanOrEqual(
                new Date(result[i].start_time).getTime(),
            );
        }
    });

    it("returns empty array for empty input", () => {
        expect(filterInvestigated([])).toEqual([]);
    });
});

describe("filterNotInvestigated", () => {
    const jobs = [
        { investigation_status: "investigated", status: "failed", start_time: "2024-03-15T10:00:00Z" },
        { investigation_status: "not_investigated", status: "passed", start_time: "2024-03-16T10:00:00Z" },
        { investigation_status: "not_investigated", status: "failed", start_time: "2024-03-17T10:00:00Z" },
    ];

    it("includes jobs that are NOT investigated AND NOT passed", () => {
        const result = filterNotInvestigated(jobs);
        expect(result).toHaveLength(1);
        expect(result[0].start_time).toBe("2024-03-17T10:00:00Z");
    });

    it("sorts by start_time descending", () => {
        const moreJobs = [
            { investigation_status: "not_investigated", status: "failed", start_time: "2024-03-10T10:00:00Z" },
            { investigation_status: "not_investigated", status: "error", start_time: "2024-03-20T10:00:00Z" },
        ];
        const result = filterNotInvestigated(moreJobs);
        expect(new Date(result[0].start_time).getTime()).toBeGreaterThan(new Date(result[1].start_time).getTime());
    });

    it("returns empty array when all jobs are investigated or passed", () => {
        const allGood = [
            { investigation_status: "investigated", status: "failed", start_time: "2024-01-01T00:00:00Z" },
            { investigation_status: "not_investigated", status: "passed", start_time: "2024-01-02T00:00:00Z" },
        ];
        expect(filterNotInvestigated(allGood)).toEqual([]);
    });
});

describe("createScreenshotUrl", () => {
    it("builds the correct proxy URL", () => {
        const url = createScreenshotUrl(
            "scylla-cluster-tests",
            "abc-123",
            "https://s3.amazonaws.com/bucket/screenshots/shot1.png",
        );
        expect(url).toBe("/api/v1/tests/scylla-cluster-tests/abc-123/screenshot/shot1.png");
    });

    it("extracts filename from the end of the link path", () => {
        const url = createScreenshotUrl("generic", "id-1", "https://cdn.example.com/a/b/c/image.jpg");
        expect(url).toBe("/api/v1/tests/generic/id-1/screenshot/image.jpg");
    });
});

describe("buildCleanResourcesCommand", () => {
    it("includes SCT_OCI_REGION_NAME for oci backend", () => {
        const cmd = buildCleanResourcesCommand("oci", ["us-ashburn-1"], "run-1");
        expect(cmd).toBe("SCT_OCI_REGION_NAME=\"us-ashburn-1\" hydra clean-resources --backend oci --test-id run-1");
    });

    it("uses SCT_REGION_NAME for aws backend", () => {
        const cmd = buildCleanResourcesCommand("aws", ["us-east-1"], "run-1");
        expect(cmd).toBe("SCT_REGION_NAME=\"us-east-1\" hydra clean-resources --backend aws --test-id run-1");
    });

    it("uses SCT_GCE_DATACENTER for gce-siren backend", () => {
        const cmd = buildCleanResourcesCommand("gce-siren", ["us-central1"], "run-1");
        expect(cmd).toBe(
            "SCT_GCE_DATACENTER=\"us-central1\" hydra clean-resources --backend gce-siren --test-id run-1",
        );
    });

    it("uses SCT_AZURE_REGION_NAME for azure backend", () => {
        const cmd = buildCleanResourcesCommand("azure", ["eastus"], "run-1");
        expect(cmd).toBe("SCT_AZURE_REGION_NAME=\"eastus\" hydra clean-resources --backend azure --test-id run-1");
    });

    it("space-joins multiple regions in the env var value", () => {
        const cmd = buildCleanResourcesCommand("aws", ["us-east-1", "us-west-2"], "run-1");
        expect(cmd).toBe(
            "SCT_REGION_NAME=\"us-east-1 us-west-2\" hydra clean-resources --backend aws --test-id run-1",
        );
    });

    it("omits the env-var prefix when regions is only the undefined_region sentinel", () => {
        const cmd = buildCleanResourcesCommand("oci", ["undefined_region"], "run-1");
        expect(cmd).toBe("hydra clean-resources --backend oci --test-id run-1");
    });

    it("omits the env-var prefix when regions is empty", () => {
        const cmd = buildCleanResourcesCommand("oci", [], "run-1");
        expect(cmd).toBe("hydra clean-resources --backend oci --test-id run-1");
    });

    it("omits the env-var prefix for an unknown backend", () => {
        const cmd = buildCleanResourcesCommand("unknown-backend", ["region-1"], "run-1");
        expect(cmd).toBe("hydra clean-resources --backend unknown-backend --test-id run-1");
    });

    it("sets the xcloud provider and environment for an xcloud run", () => {
        const cmd = buildCleanResourcesCommand("xcloud", ["us-east-1"], "run-1", { provider: "aws", env: "lab" });
        expect(cmd).toBe(
            "SCT_XCLOUD_PROVIDER=\"aws\" SCT_XCLOUD_ENV=\"lab\" hydra clean-resources --backend xcloud --test-id run-1",
        );
    });

    it("leaves out an xcloud value the run does not know", () => {
        const cmd = buildCleanResourcesCommand("xcloud", [], "run-1", { provider: "gce", env: null });
        expect(cmd).toBe("SCT_XCLOUD_PROVIDER=\"gce\" hydra clean-resources --backend xcloud --test-id run-1");
    });

    it("ignores xcloud values on another backend", () => {
        const cmd = buildCleanResourcesCommand("aws", ["us-east-1"], "run-1", { provider: "aws", env: "lab" });
        expect(cmd).toBe("SCT_REGION_NAME=\"us-east-1\" hydra clean-resources --backend aws --test-id run-1");
    });
});

describe("buildCleanResourcesJobUrl", () => {
    const job = "https://jenkins.scylladb.com/view/QA/job/QA-tools/job/hydra-clean-test-resources/parambuild/";

    it("passes the test id and the backend", () => {
        expect(buildCleanResourcesJobUrl("aws", "run-1")).toBe(`${job}?test_id=run-1&backend=aws`);
    });

    it("passes the xcloud provider and environment for an xcloud run", () => {
        expect(buildCleanResourcesJobUrl("xcloud", "run-1", { provider: "aws", env: "lab" })).toBe(
            `${job}?test_id=run-1&backend=xcloud&xcloud_provider=aws&xcloud_env=lab`,
        );
    });

    it("leaves out the xcloud values the run does not know", () => {
        expect(buildCleanResourcesJobUrl("xcloud", "run-1", { provider: null, env: null })).toBe(
            `${job}?test_id=run-1&backend=xcloud`,
        );
    });
});

describe("buildMonitorCommands", () => {
    const monitor = { name: "sct-monitor-node-6c1f8a2b-0-1" };
    const commands = (runningMonitor, runFinished) =>
        buildMonitorCommands("t-1", runningMonitor, runFinished).map((entry) => [entry.label, ...entry.commands]);
    const restore = ["Restore monitor", "hydra investigate show-monitor t-1", "uv run sct.py investigate show-monitor t-1"];

    it("tunnels to Grafana and Prometheus of a running monitor", () => {
        expect(commands(monitor, false)).toEqual([
            [
                "Grafana",
                "hydra tunnel -t t-1 -p 3000 sct-monitor-node-6c1f8a2b-0-1",
                "uv run sct.py tunnel -t t-1 -p 3000 sct-monitor-node-6c1f8a2b-0-1",
            ],
            [
                "Prometheus",
                "hydra tunnel -t t-1 -p 9090 sct-monitor-node-6c1f8a2b-0-1",
                "uv run sct.py tunnel -t t-1 -p 9090 sct-monitor-node-6c1f8a2b-0-1",
            ],
        ]);
    });

    it("restores the monitor of a finished run whose monitor is terminated", () => {
        expect(commands(undefined, true)).toEqual([restore]);
    });

    it("offers both the tunnel and the restore while a finished run keeps its monitor up", () => {
        expect(commands(monitor, true).map(([label]) => label)).toEqual(["Grafana", "Prometheus", "Restore monitor"]);
    });

    it("offers nothing for a run in progress without a running monitor", () => {
        expect(commands(undefined, false)).toEqual([]);
    });
});

describe("buildSshCommands", () => {
    const node = (state) => ({ name: "sct-db-node-6c1f8a2b-0-1", state });

    it("gives ssh for a running node", () => {
        expect(buildSshCommands("t-1", node("running"))).toEqual([
            {
                label: "SSH",
                commands: [
                    "hydra ssh -t t-1 sct-db-node-6c1f8a2b-0-1",
                    "uv run sct.py ssh -t t-1 sct-db-node-6c1f8a2b-0-1",
                ],
            },
        ]);
    });

    it("gives nothing for a terminated node", () => {
        expect(buildSshCommands("t-1", node("terminated"))).toEqual([]);
    });
});

describe("isMonitorResource", () => {
    it("accepts the monitor type or an older monitor name", () => {
        expect(isMonitorResource({ name: "x", resource_type: "monitor" })).toBe(true);
        expect(isMonitorResource({ name: "sct-monitor-node-a-0-1" })).toBe(true);
        expect(isMonitorResource({ name: "sct-db-node-a-0-1", resource_type: "db-node" })).toBe(false);
    });
});

describe("runUrl", () => {
    it("links a run by its build id and build number", () => {
        expect(runUrl("scylla-master/longevity/longevity-100gb-4h", 412))
            .toBe("/test/scylla-master/longevity/longevity-100gb-4h/412");
    });

    it("appends the tab", () => {
        expect(runUrl("job", 7, "events")).toBe("/test/job/7/events");
    });
});
