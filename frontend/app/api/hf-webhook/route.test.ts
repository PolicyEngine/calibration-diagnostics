import { afterEach, expect, jest, spyOn, test } from "bun:test";

import {
  resolveHfWebhookConfig,
  type HfWebhookConfig,
} from "@/lib/microcosm/hf-webhook-config";
import {
  createHfWebhookHandler,
  type HfWebhookHandlerDependencies,
} from "@/lib/microcosm/hf-webhook-handler";

const REPOSITORIES = {
  usRelease: "example/us-release",
  usStaging: "example/us-staging",
  ukRelease: "example/uk-release",
  ukStaging: "example/uk-staging",
  beRelease: "example/be-release",
} as const;

const TEST_REPOSITORIES: HfWebhookConfig["repositories"] = new Map([
  [REPOSITORIES.usRelease, { country: "us", kind: "release", repo: REPOSITORIES.usRelease }],
  [REPOSITORIES.usStaging, { country: "us", kind: "staging", repo: REPOSITORIES.usStaging }],
  [REPOSITORIES.ukRelease, { country: "uk", kind: "release", repo: REPOSITORIES.ukRelease }],
  [REPOSITORIES.ukStaging, { country: "uk", kind: "staging", repo: REPOSITORIES.ukStaging }],
  [REPOSITORIES.beRelease, { country: "be", kind: "release", repo: REPOSITORIES.beRelease }],
]);

// The collector and the Vercel OIDC token are placeholders: the collector's
// address is answered by a fake, and the token is a fake value.
const COLLECTOR_URL = "https://collector.example";
const TREE_BUILDS_URL = `${COLLECTOR_URL}/v1/calibration-tree-builds`;
const RELEASE_ALERTS_URL = `${COLLECTOR_URL}/v1/release-alerts`;
const OIDC_TOKEN = "test-vercel-oidc-token";

interface WebhookConfigOptions {
  /** HF_WEBHOOK_SECRET; "test-webhook-secret" unless given (undefined for none). */
  secret?: string;
  /** MICROCOSM_TELEMETRY_COLLECTOR_URL; COLLECTOR_URL unless given (undefined for none). */
  collectorUrl?: string;
  /** The registrations; the test repositories unless given. */
  repositories?: HfWebhookConfig["repositories"];
  /** Further deployment settings, such as the former Slack and Hugging Face ones. */
  environment?: Record<string, string>;
}

/**
 * The webhook's configuration as the route resolves it from the deployment's
 * settings, with the test repositories in place of the registered ones.
 */
function webhookConfig(options: WebhookConfigOptions = {}): HfWebhookConfig {
  return {
    ...resolveHfWebhookConfig({
      ...options.environment,
      HF_WEBHOOK_SECRET: "secret" in options ? options.secret : "test-webhook-secret",
      MICROCOSM_TELEMETRY_COLLECTOR_URL:
        "collectorUrl" in options ? options.collectorUrl : COLLECTOR_URL,
    }),
    repositories: options.repositories ?? new Map(TEST_REPOSITORIES),
  };
}

function handler(
  fetchImplementation: HfWebhookHandlerDependencies["fetch"],
  options: WebhookConfigOptions = {},
) {
  return createHfWebhookHandler(webhookConfig(options), {
    fetch: fetchImplementation,
    vercelOidcToken: async () => OIDC_TOKEN,
  });
}

function request(
  payload: unknown,
  secret = "test-webhook-secret",
  extraHeaders: Record<string, string> = {},
) {
  return new Request("https://dashboard.example/api/hf-webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-webhook-secret": secret,
      ...extraHeaders,
    },
    body: JSON.stringify(payload),
  });
}

function querySecretRequest(payload: unknown, secret = "test-webhook-secret") {
  const url = new URL("https://dashboard.example/api/hf-webhook");
  url.searchParams.set("secret", secret);
  return new Request(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
}

function testSha(index: number): string {
  return (index + 1).toString(16).padStart(40, "0");
}

test("webhook rejects invalid authentication before sending any request", async () => {
  let fetched = false;
  const POST = handler(async () => {
    fetched = true;
    return new Response(null, { status: 204 });
  });

  const response = await POST(request({}, "wrong"));

  expect(response.status).toBe(401);
  expect(fetched).toBe(false);
});

test("webhook rejects requests when its configured secret is missing", async () => {
  let fetched = false;
  const POST = handler(
    async () => {
      fetched = true;
      return new Response(null, { status: 204 });
    },
    { secret: undefined },
  );

  const response = await POST(request({}));

  expect(response.status).toBe(401);
  expect(fetched).toBe(false);
});

test("webhook accepts the documented query-parameter secret", async () => {
  let fetched = false;
  const POST = handler(async () => {
    fetched = true;
    return new Response(null, { status: 204 });
  });

  const response = await POST(
    querySecretRequest({
      repo: { name: "someone/unregistered" },
      updatedRefs: [],
    }),
  );

  expect(response.status).toBe(200);
  expect(fetched).toBe(false);
});

test("webhook acknowledges unrelated repositories without sending any request", async () => {
  let fetched = false;
  const POST = handler(async () => {
    fetched = true;
    return new Response(null, { status: 204 });
  });

  const response = await POST(
    request({
      repo: { name: "someone/unregistered" },
      updatedRefs: [
        {
          ref: "refs/tags/microcosm-us-release",
          oldSha: null,
          newSha: "1".repeat(40),
        },
      ],
    }),
  );

  expect(response.status).toBe(200);
  expect(fetched).toBe(false);
});

test("staging tag updates are acknowledged without a tree build request", async () => {
  let fetched = false;
  const POST = handler(async () => {
    fetched = true;
    return new Response(null, { status: 204 });
  });

  const response = await POST(
    request({
      repo: { name: REPOSITORIES.usStaging },
      updatedRefs: [
        {
          ref: "refs/tags/not-a-finalized-run",
          oldSha: null,
          newSha: "4".repeat(40),
        },
      ],
    }),
  );

  expect(response.status).toBe(200);
  expect(fetched).toBe(false);
  expect(await response.json()).toEqual({ ok: true, country: "us" });
});

// -- Requests to the collector ------------------------------------------------
//
// Each delivery that starts a build asks the telemetry collector to queue a
// calibration-tree build of the country and kind,
// `POST /v1/calibration-tree-builds` (microcosm-collector#66). A release
// repository's main update also asks it to post the update's Slack release
// alerts, `POST /v1/release-alerts` (tracker task 6b · 15): the collector
// compares releases.json at the two commits and posts to the country's
// channel, so the webhook itself reads nothing from Hugging Face and posts
// nothing to Slack.

const NOT_BEFORE = "2026-11-13T12:10:00+00:00";
// Text of a collector error answer, which must never reach the webhook's answer.
const COLLECTOR_REFUSAL = "collector-refusal-detail";
const RETRY_DETAIL = "Unable to queue the calibration tree build; retry the delivery.";
const RELEASE_ALERTS_RETRY_DETAIL =
  "Unable to ask the collector to post the release alerts; retry the delivery.";

/** The collector's answer to one request, given the request's options. */
type CollectorAnswer = (init: RequestInit) => Response | Promise<Response>;

interface CapturedRequest {
  url: string;
  init: RequestInit;
}

interface UpdatedRefPayload {
  ref: string;
  oldSha: string | null;
  newSha: string | null;
}

function treeBuildTaskId(country: string, kind: string): string {
  return `calibration-trees-${country}-${kind}-2950000`;
}

function releaseAlertsTaskId(country: string): string {
  return `release-alerts-${country}-none-${"b".repeat(40)}`;
}

/** The collector's 202 answer for a queued request (#66's route). */
function queuedTreeBuild(
  outcome: "queued" | "already_queued" = "queued",
  country = "us",
  kind = "staging",
): () => Response {
  return () =>
    Response.json(
      {
        status: outcome,
        task_id: treeBuildTaskId(country, kind),
        country,
        kind,
        not_before: NOT_BEFORE,
      },
      { status: 202 },
    );
}

/**
 * The collector's 202 answer for a queued release-alert request (6b · 15's
 * route): its task runs at once, so the answer has no not_before.
 */
function queuedReleaseAlerts(
  outcome: "queued" | "already_queued" = "queued",
  country = "uk",
): () => Response {
  return () =>
    Response.json(
      { status: outcome, task_id: releaseAlertsTaskId(country), country },
      { status: 202 },
    );
}

function delivery(repo: string, updatedRefs: UpdatedRefPayload[]) {
  return { repo: { name: repo }, updatedRefs };
}

function mainUpdate(newSha: string, oldSha: string | null = testSha(30)): UpdatedRefPayload {
  return { ref: "refs/heads/main", oldSha, newSha };
}

function newTag(name: string, newSha: string): UpdatedRefPayload {
  return { ref: `refs/tags/${name}`, oldSha: null, newSha };
}

/**
 * A webhook whose fetch serves the collector (a 202 "queued" for each
 * request unless `collector` or `releaseAlerts` is given), records the
 * collector requests, and refuses and records every other address.
 */
function collectorWebhook(options: {
  /** The collector's answer to a calibration-tree build request. */
  collector?: CollectorAnswer;
  /** The collector's answer to a release-alert request. */
  releaseAlerts?: CollectorAnswer;
  config?: WebhookConfigOptions;
  vercelOidcToken?: () => Promise<string>;
} = {}) {
  const collectorRequests: CapturedRequest[] = [];
  const otherRequests: string[] = [];
  let tokenReads = 0;
  const fetchImplementation: HfWebhookHandlerDependencies["fetch"] = async (input, init) => {
    const url = String(input);
    if (url === RELEASE_ALERTS_URL) {
      collectorRequests.push({ url, init: init ?? {} });
      return (options.releaseAlerts ?? queuedReleaseAlerts())(init ?? {});
    }
    if (url.startsWith(`${COLLECTOR_URL}/`)) {
      collectorRequests.push({ url, init: init ?? {} });
      return (options.collector ?? queuedTreeBuild())(init ?? {});
    }
    otherRequests.push(url);
    throw new Error(`Unexpected URL ${url}`);
  };
  const POST = createHfWebhookHandler(webhookConfig(options.config), {
    fetch: fetchImplementation,
    vercelOidcToken:
      options.vercelOidcToken ??
      (async () => {
        tokenReads += 1;
        return OIDC_TOKEN;
      }),
  });
  return { POST, collectorRequests, otherRequests, tokenReads: () => tokenReads };
}

/**
 * One delivery to a new collectorWebhook, with console.error, console.warn
 * and console.info captured, sent with `webhookId` as its Webhook-Id header
 * when given. The global fetch, which nothing may call, is replaced for the
 * delivery by one that records each address and refuses it.
 */
async function deliver(
  payload: unknown,
  options: Parameters<typeof collectorWebhook>[0] = {},
  webhookId?: string,
) {
  const webhook = collectorWebhook(options);
  const globalFetches: string[] = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: string | URL | Request) => {
    globalFetches.push(String(input));
    throw new Error(`Unexpected global fetch of ${String(input)}`);
  }) as unknown as typeof fetch;
  const logged = spyOn(console, "error").mockImplementation(() => {});
  const warned = spyOn(console, "warn").mockImplementation(() => {});
  const answerLog = spyOn(console, "info").mockImplementation(() => {});
  try {
    const response = await webhook.POST(
      request(payload, undefined, webhookId ? { "webhook-id": webhookId } : {}),
    );
    const text = await response.text();
    return {
      status: response.status,
      text,
      body: JSON.parse(text),
      collectorRequests: webhook.collectorRequests,
      otherRequests: webhook.otherRequests,
      globalFetches,
      tokenReads: webhook.tokenReads(),
      logged: logged.mock.calls.map((call) => call.map(String).join(" ")),
      warned: warned.mock.calls.map((call) => call.map(String).join(" ")),
      answersLogged: answerLog.mock.calls.map((call) => call.map(String).join(" ")),
    };
  } finally {
    logged.mockRestore();
    warned.mockRestore();
    answerLog.mockRestore();
    globalThis.fetch = originalFetch;
  }
}

/** What the failure checks below read of a delivery's result. */
type DeliveryResult = Pick<
  Awaited<ReturnType<typeof deliver>>,
  "status" | "text" | "body" | "logged"
>;

/** The one request to `url` among `requests`: a POST with the token and `body`. */
function expectCollectorRequest(
  requests: CapturedRequest[],
  url: string,
  body: Record<string, unknown>,
) {
  const sent = requests.filter((captured) => captured.url === url);
  expect(sent).toHaveLength(1);
  expect(sent[0].init.method).toBe("POST");
  expect(Object.fromEntries(new Headers(sent[0].init.headers).entries())).toEqual({
    authorization: `Bearer ${OIDC_TOKEN}`,
    "content-type": "application/json",
  });
  expect(JSON.parse(String(sent[0].init.body))).toEqual(body);
}

/** The delivery's only collector request is this calibration-tree build request. */
function expectOneTreeBuildRequest(
  requests: CapturedRequest[],
  body: Record<string, unknown>,
) {
  expect(requests.map((captured) => captured.url)).toEqual([TREE_BUILDS_URL]);
  expectCollectorRequest(requests, TREE_BUILDS_URL, body);
}

const requestedUrls = (requests: CapturedRequest[]) => requests.map((captured) => captured.url);

test("a staging repository's main update asks the collector to queue a staging calibration-tree build", async () => {
  for (const [repo, country] of [
    [REPOSITORIES.usStaging, "us"],
    [REPOSITORIES.ukStaging, "uk"],
  ] as const) {
    const commit = testSha(40);
    const result = await deliver(delivery(repo, [mainUpdate(commit)]));

    expect(result.status).toBe(200);
    expectOneTreeBuildRequest(result.collectorRequests, {
      country,
      kind: "staging",
      hf_repo: repo,
      hf_ref: "refs/heads/main",
      hf_commit: commit,
    });
  }
});

test("a release repository's new tag and main update in one delivery ask the collector for one release calibration-tree build, naming the tag", async () => {
  const tagCommit = testSha(41);
  const result = await deliver(
    delivery(REPOSITORIES.usRelease, [
      newTag("microcosm-us-2026-11-13", tagCommit),
      mainUpdate(testSha(42)),
    ]),
    { collector: queuedTreeBuild("queued", "us", "release") },
  );

  expect(result.status).toBe(200);
  expectCollectorRequest(result.collectorRequests, TREE_BUILDS_URL, {
    country: "us",
    kind: "release",
    hf_repo: REPOSITORIES.usRelease,
    hf_ref: "refs/tags/microcosm-us-2026-11-13",
    hf_commit: tagCommit,
  });
});

test("a release repository's main update without a new tag asks the collector to queue a release calibration-tree build", async () => {
  const commit = testSha(43);
  const result = await deliver(delivery(REPOSITORIES.ukRelease, [mainUpdate(commit)]), {
    collector: queuedTreeBuild("queued", "uk", "release"),
  });

  expect(result.status).toBe(200);
  expectCollectorRequest(result.collectorRequests, TREE_BUILDS_URL, {
    country: "uk",
    kind: "release",
    hf_repo: REPOSITORIES.ukRelease,
    hf_ref: "refs/heads/main",
    hf_commit: commit,
  });
});

test("a Belgian release asks the collector to queue a release calibration-tree build for be", async () => {
  const tagCommit = testSha(44);
  const result = await deliver(
    delivery(REPOSITORIES.beRelease, [newTag("microcosm-be-2026-11-13", tagCommit)]),
    { collector: queuedTreeBuild("queued", "be", "release") },
  );

  expect(result.status).toBe(200);
  expectOneTreeBuildRequest(result.collectorRequests, {
    country: "be",
    kind: "release",
    hf_repo: REPOSITORIES.beRelease,
    hf_ref: "refs/tags/microcosm-be-2026-11-13",
    hf_commit: tagCommit,
  });
});

test("the collector requests name the repository as configured, not as the delivery spells it", async () => {
  // The collector compares the name exactly, so neither the delivery's
  // spelling nor its lower-case form would do.
  const configured = "Example/us-Release";
  const result = await deliver(
    delivery("EXAMPLE/US-RELEASE", [mainUpdate(testSha(45))]),
    {
      config: {
        repositories: new Map([
          [configured.toLowerCase(), { country: "us", kind: "release", repo: configured }],
        ]),
      },
    },
  );

  expect(result.status).toBe(200);
  expect(requestedUrls(result.collectorRequests)).toEqual([TREE_BUILDS_URL, RELEASE_ALERTS_URL]);
  for (const sent of result.collectorRequests) {
    expect(JSON.parse(String(sent.init.body)).hf_repo).toBe(configured);
  }
});

test("a malformed ref or commit is left out of the collector request, which is still sent", async () => {
  // Tag names the collector's ref pattern refuses: a leading dot, a space,
  // and more than 200 characters.
  for (const tag of [".hidden", "two words", "a".repeat(201)]) {
    const commit = testSha(46);
    const result = await deliver(delivery(REPOSITORIES.beRelease, [newTag(tag, commit)]));

    expect(result.status).toBe(200);
    expectOneTreeBuildRequest(result.collectorRequests, {
      country: "be",
      kind: "release",
      hf_repo: REPOSITORIES.beRelease,
      hf_commit: commit,
    });
  }

  // Commits that are not 40 lower-case hexadecimal characters.
  for (const commit of ["A".repeat(40), "abc123"]) {
    const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(commit)]));

    expect(result.status).toBe(200);
    expectOneTreeBuildRequest(result.collectorRequests, {
      country: "us",
      kind: "staging",
      hf_repo: REPOSITORIES.usStaging,
      hf_ref: "refs/heads/main",
    });
  }
});

test("the Vercel OIDC token is read for each collector request, never when the handler is created", async () => {
  const tokens = ["first-oidc-token", "second-oidc-token"];
  let reads = 0;
  const webhook = collectorWebhook({
    vercelOidcToken: async () => tokens[reads++] ?? "unexpected-oidc-token",
  });

  expect(reads).toBe(0);
  for (const commit of [testSha(47), testSha(48)]) {
    const response = await webhook.POST(
      request(delivery(REPOSITORIES.usStaging, [mainUpdate(commit)])),
    );
    expect(response.status).toBe(200);
  }

  expect(reads).toBe(2);
  expect(
    webhook.collectorRequests.map((sent) => new Headers(sent.init.headers).get("Authorization")),
  ).toEqual(["Bearer first-oidc-token", "Bearer second-oidc-token"]);
});

test("a 202 from the collector answers 200 with its queued or already_queued tree build", async () => {
  for (const outcome of ["queued", "already_queued"] as const) {
    const result = await deliver(delivery(REPOSITORIES.ukStaging, [mainUpdate(testSha(50))]), {
      collector: queuedTreeBuild(outcome, "uk", "staging"),
    });

    expect(result.status).toBe(200);
    expect(result.body).toEqual({
      ok: true,
      country: "uk",
      tree_build: {
        status: outcome,
        task_id: treeBuildTaskId("uk", "staging"),
        not_before: NOT_BEFORE,
      },
    });
    expect(result.logged).toEqual([]);
  }
});

/**
 * A failed collector request. A failure that may pass answers 503, so that
 * Hugging Face retries the delivery; a lasting one answers 200.
 */
function expectFailedTreeBuild(
  result: DeliveryResult,
  expectedStatus: 200 | 503,
) {
  expect(result.status).toBe(expectedStatus);
  if (expectedStatus === 503) {
    expect(result.body.detail).toBe(RETRY_DETAIL);
    expect(result.body).not.toHaveProperty("ok");
    expect(result.logged.some((entry) => entry.includes("answering 503"))).toBe(true);
  } else {
    expect(result.body.ok).toBe(true);
    expect(result.logged.some((entry) => entry.includes("answering 503"))).toBe(false);
  }
  expect(result.body.tree_build).toMatchObject({ status: "failed" });
  expect(Object.keys(result.body.tree_build).sort()).toEqual(["detail", "status"]);
  expect(typeof result.body.tree_build.detail).toBe("string");
  expect(result.logged.length).toBeGreaterThan(0);
  // Neither the token nor the collector's own text reaches the answer, and
  // the token is never logged.
  expect(result.text).not.toContain(OIDC_TOKEN);
  expect(result.text).not.toContain(COLLECTOR_REFUSAL);
  expect(result.logged.join("\n")).not.toContain(OIDC_TOKEN);
}

test("a collector refusal that a retry cannot change is a failed tree build: logged with its status, and the delivery answers 200", async () => {
  for (const code of [401, 403, 404, 413, 422]) {
    const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(51))]), {
      collector: () => Response.json({ detail: COLLECTOR_REFUSAL }, { status: code }),
    });

    expectFailedTreeBuild(result, 200);
    expect(result.body.tree_build.detail).toContain(String(code));
    expect(result.logged.some((entry) => entry.includes(String(code)))).toBe(true);
  }
});

test("a collector answer that may pass is a failed tree build answered 503, so Hugging Face retries the delivery", async () => {
  for (const code of [429, 500, 502, 503, 504]) {
    const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(51))]), {
      collector: () => Response.json({ detail: COLLECTOR_REFUSAL }, { status: code }),
    });

    expectFailedTreeBuild(result, 503);
    expect(result.body).toEqual({
      detail: RETRY_DETAIL,
      tree_build: { status: "failed", detail: `The collector answered HTTP ${code}.` },
    });
    expect(result.logged.some((entry) => entry.includes(String(code)))).toBe(true);
  }
});

test("a network failure or a timeout reaching the collector is a failed tree build answered 503", async () => {
  const failures: Array<[CollectorAnswer, string]> = [
    [() => { throw new TypeError("fetch failed"); }, "could not be reached"],
    [() => { throw new DOMException("The operation timed out.", "TimeoutError"); }, "15 seconds"],
  ];
  for (const [failure, detail] of failures) {
    const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(52))]), {
      collector: failure,
    });

    expectFailedTreeBuild(result, 503);
    expect(result.body.tree_build.detail).toContain(detail);
    expect(result.collectorRequests).toHaveLength(1);
    expect(result.collectorRequests[0].init.signal).toBeInstanceOf(AbortSignal);
  }
});

// Failures that may pass: an error status, a collector that cannot be reached,
// and one that does not answer within the time limit.
const COLLECTOR_FAILURES_THAT_MAY_PASS: CollectorAnswer[] = [
  () => Response.json({ detail: COLLECTOR_REFUSAL }, { status: 503 }),
  () => {
    throw new TypeError("fetch failed");
  },
  () => {
    throw new DOMException("The operation timed out.", "TimeoutError");
  },
];

// Failures a retry cannot change: refusals, and a 202 that is not a queued request.
const LASTING_COLLECTOR_FAILURES: CollectorAnswer[] = [
  () => Response.json({ detail: COLLECTOR_REFUSAL }, { status: 403 }),
  () => Response.json({ detail: COLLECTOR_REFUSAL }, { status: 404 }),
  () => Response.json({ detail: COLLECTOR_REFUSAL }, { status: 422 }),
  () => new Response(COLLECTOR_REFUSAL, { status: 202 }),
];

// -- Release alerts, posted by the collector ------------------------------------

const UK_SLACK_WEBHOOK = "https://hooks.slack.example/services/uk-placeholder";
const MALFORMED_COMMIT_DETAIL =
  "A commit of the main update is not 40 lower-case hexadecimal characters, so the collector was not asked for release alerts.";

test("a release repository's main update asks the collector to post its release alerts, after the tree-build request", async () => {
  // Belgium too: which countries have a Slack channel is the collector's
  // setting, so the webhook asks for every release repository.
  for (const [repo, country] of [
    [REPOSITORIES.usRelease, "us"],
    [REPOSITORIES.ukRelease, "uk"],
    [REPOSITORIES.beRelease, "be"],
  ] as const) {
    const before = testSha(90);
    const after = testSha(91);
    const result = await deliver(delivery(repo, [mainUpdate(after, before)]), {
      collector: queuedTreeBuild("queued", country, "release"),
      releaseAlerts: queuedReleaseAlerts("queued", country),
    });

    expect(result.status).toBe(200);
    expect(requestedUrls(result.collectorRequests)).toEqual([TREE_BUILDS_URL, RELEASE_ALERTS_URL]);
    expectCollectorRequest(result.collectorRequests, RELEASE_ALERTS_URL, {
      country,
      hf_repo: repo,
      old_commit: before,
      new_commit: after,
    });
    // The release-alert request has a deadline of its own, not the tree-build
    // request's.
    const [treeBuildRequest, alertRequest] = result.collectorRequests;
    expect(alertRequest.init.signal).toBeInstanceOf(AbortSignal);
    expect(alertRequest.init.signal).not.toBe(treeBuildRequest.init.signal);
    expect(result.tokenReads).toBe(2);
    expect(result.body).toEqual({
      ok: true,
      country,
      tree_build: {
        status: "queued",
        task_id: treeBuildTaskId(country, "release"),
        not_before: NOT_BEFORE,
      },
      release_alerts: { status: "queued", task_id: releaseAlertsTaskId(country) },
    });
    expect(result.logged).toEqual([]);
  }
});

test("the collector's already_queued answer to a repeated release-alert request is answered 200", async () => {
  const result = await deliver(
    delivery(REPOSITORIES.ukRelease, [mainUpdate(testSha(93), testSha(92))]),
    {
      collector: queuedTreeBuild("already_queued", "uk", "release"),
      releaseAlerts: queuedReleaseAlerts("already_queued", "uk"),
    },
  );

  expect(result.status).toBe(200);
  expect(result.body.release_alerts).toEqual({
    status: "already_queued",
    task_id: releaseAlertsTaskId("uk"),
  });
  expect(result.logged).toEqual([]);
});

test("even with the former Hugging Face token and Slack settings, the webhook reads nothing from Hugging Face and posts nothing to Slack", async () => {
  const before = testSha(94);
  const after = testSha(95);
  const priorWebhook = process.env.SLACK_WEBHOOK_MICROCOSM_UK;
  process.env.SLACK_WEBHOOK_MICROCOSM_UK = UK_SLACK_WEBHOOK;
  try {
    const result = await deliver(
      delivery(REPOSITORIES.ukRelease, [
        newTag("microcosm-uk-2026-12-01", after),
        mainUpdate(after, before),
      ]),
      {
        config: {
          environment: { HF_TOKEN: "test-hf-token", SLACK_WEBHOOK_MICROCOSM_UK: UK_SLACK_WEBHOOK },
        },
        collector: queuedTreeBuild("queued", "uk", "release"),
        releaseAlerts: queuedReleaseAlerts("queued", "uk"),
      },
    );

    expect(result.status).toBe(200);
    expect(result.otherRequests).toEqual([]);
    expect(result.globalFetches).toEqual([]);
    expect(requestedUrls(result.collectorRequests)).toEqual([TREE_BUILDS_URL, RELEASE_ALERTS_URL]);
    // The answer names no alert the webhook posted itself.
    expect(Object.keys(result.body).sort()).toEqual([
      "country",
      "ok",
      "release_alerts",
      "tree_build",
    ]);
  } finally {
    if (priorWebhook == null) delete process.env.SLACK_WEBHOOK_MICROCOSM_UK;
    else process.env.SLACK_WEBHOOK_MICROCOSM_UK = priorWebhook;
  }
});

test("a catch-up payload with several new tags and a main update requests one build, naming the newest tag, and one release-alert request for main", async () => {
  const before = testSha(86);
  const after = testSha(87);
  const tags = ["microcosm-uk-2026-11-16", "microcosm-uk-2026-11-17"];
  const result = await deliver(
    delivery(REPOSITORIES.ukRelease, [
      newTag(tags[0], testSha(88)),
      newTag(tags[1], testSha(89)),
      mainUpdate(after, before),
    ]),
    { collector: queuedTreeBuild("queued", "uk", "release") },
  );

  expect(result.status).toBe(200);
  expect(requestedUrls(result.collectorRequests)).toEqual([TREE_BUILDS_URL, RELEASE_ALERTS_URL]);
  expectCollectorRequest(result.collectorRequests, TREE_BUILDS_URL, {
    country: "uk",
    kind: "release",
    hf_repo: REPOSITORIES.ukRelease,
    hf_ref: `refs/tags/${tags[1]}`,
    hf_commit: testSha(89),
  });
  expectCollectorRequest(result.collectorRequests, RELEASE_ALERTS_URL, {
    country: "uk",
    hf_repo: REPOSITORIES.ukRelease,
    old_commit: before,
    new_commit: after,
  });
  // New tags get no alert of their own: releases.json records every build.
  expect(result.globalFetches).toEqual([]);
});

test("a staging repository's main update and a release tag without a main update ask for no release alerts", async () => {
  const staging = await deliver(delivery(REPOSITORIES.ukStaging, [mainUpdate(testSha(96))]), {
    collector: queuedTreeBuild("queued", "uk", "staging"),
  });
  expect(staging.status).toBe(200);
  expect(requestedUrls(staging.collectorRequests)).toEqual([TREE_BUILDS_URL]);
  expect(staging.body).not.toHaveProperty("release_alerts");

  const tagOnly = await deliver(
    delivery(REPOSITORIES.ukRelease, [newTag("microcosm-uk-2026-12-01", testSha(97))]),
    { collector: queuedTreeBuild("queued", "uk", "release") },
  );
  expect(tagOnly.status).toBe(200);
  expect(requestedUrls(tagOnly.collectorRequests)).toEqual([TREE_BUILDS_URL]);
  expect(tagOnly.body).not.toHaveProperty("release_alerts");
});

test("a main update without a commit before it asks for its release alerts with a null old commit", async () => {
  // A new main: the collector compares an empty record with the new one.
  const after = testSha(98);
  const result = await deliver(delivery(REPOSITORIES.ukRelease, [mainUpdate(after, null)]), {
    collector: queuedTreeBuild("queued", "uk", "release"),
  });

  expect(result.status).toBe(200);
  expectCollectorRequest(result.collectorRequests, RELEASE_ALERTS_URL, {
    country: "uk",
    hf_repo: REPOSITORIES.ukRelease,
    old_commit: null,
    new_commit: after,
  });
  expect(result.body.release_alerts).toMatchObject({ status: "queued" });
  expect(result.warned).toEqual([]);
});

test("a main update with a malformed commit sends no release-alert request, and the answer and the log say why", async () => {
  for (const update of [
    mainUpdate("A".repeat(40), testSha(99)),
    mainUpdate(testSha(100), "abc123"),
  ]) {
    const result = await deliver(delivery(REPOSITORIES.ukRelease, [update]), {
      collector: queuedTreeBuild("queued", "uk", "release"),
    });

    expect(result.status).toBe(200);
    expect(requestedUrls(result.collectorRequests)).toEqual([TREE_BUILDS_URL]);
    expect(result.body.release_alerts).toEqual({
      status: "not_sent",
      detail: MALFORMED_COMMIT_DETAIL,
    });
    expect(result.warned.some((entry) => entry.includes(MALFORMED_COMMIT_DETAIL))).toBe(true);
  }
});

/** A failed release-alert request after a queued tree build. */
function expectFailedReleaseAlerts(
  result: DeliveryResult,
  expectedStatus: 200 | 503,
) {
  expect(result.status).toBe(expectedStatus);
  if (expectedStatus === 503) {
    expect(result.body.detail).toBe(RELEASE_ALERTS_RETRY_DETAIL);
    expect(result.body).not.toHaveProperty("ok");
    expect(result.logged.some((entry) => entry.includes("answering 503"))).toBe(true);
  } else {
    expect(result.body.ok).toBe(true);
    expect(result.logged.some((entry) => entry.includes("answering 503"))).toBe(false);
  }
  expect(result.body.tree_build).toMatchObject({ status: "queued" });
  expect(result.body).toHaveProperty("release_alerts");
  expect(result.body.release_alerts).toMatchObject({ status: "failed" });
  expect(Object.keys(result.body.release_alerts).sort()).toEqual(["detail", "status"]);
  expect(result.logged.some((entry) => entry.includes("Release alert request"))).toBe(true);
  expect(result.text).not.toContain(OIDC_TOKEN);
  expect(result.text).not.toContain(COLLECTOR_REFUSAL);
  expect(result.logged.join("\n")).not.toContain(OIDC_TOKEN);
}

test("a release-alert request failure that may pass answers 503, so Hugging Face retries the delivery, and the retry sends both requests again", async () => {
  const update = delivery(REPOSITORIES.ukRelease, [mainUpdate(testSha(102), testSha(101))]);
  for (const releaseAlerts of COLLECTOR_FAILURES_THAT_MAY_PASS) {
    const failed = await deliver(update, {
      collector: queuedTreeBuild("queued", "uk", "release"),
      releaseAlerts,
    });
    expectFailedReleaseAlerts(failed, 503);
    expect(requestedUrls(failed.collectorRequests)).toEqual([TREE_BUILDS_URL, RELEASE_ALERTS_URL]);

    // The collector answers both repeats already_queued, so the retry starts
    // no second build and posts no alert twice.
    const retried = await deliver(update, {
      collector: queuedTreeBuild("already_queued", "uk", "release"),
      releaseAlerts: queuedReleaseAlerts("already_queued", "uk"),
    });
    expect(retried.status).toBe(200);
    expect(requestedUrls(retried.collectorRequests)).toEqual([TREE_BUILDS_URL, RELEASE_ALERTS_URL]);
    expect(retried.body.release_alerts).toMatchObject({ status: "already_queued" });
  }
});

test("a release-alert request refusal that a retry cannot change is reported as failed release alerts in a 200 answer", async () => {
  for (const releaseAlerts of LASTING_COLLECTOR_FAILURES) {
    const result = await deliver(
      delivery(REPOSITORIES.ukRelease, [mainUpdate(testSha(104), testSha(103))]),
      { collector: queuedTreeBuild("queued", "uk", "release"), releaseAlerts },
    );

    expectFailedReleaseAlerts(result, 200);
  }
});

test("a tree-build failure that may pass answers 503 before the release-alert request is sent", async () => {
  for (const collector of COLLECTOR_FAILURES_THAT_MAY_PASS) {
    const result = await deliver(
      delivery(REPOSITORIES.ukRelease, [mainUpdate(testSha(106), testSha(105))]),
      { collector },
    );

    expectFailedTreeBuild(result, 503);
    expect(requestedUrls(result.collectorRequests)).toEqual([TREE_BUILDS_URL]);
    expect(result.body).not.toHaveProperty("release_alerts");
  }
});

test("a lasting tree-build failure still sends the release-alert request: the answer is 200 with a failed tree build and the queued release alerts", async () => {
  for (const collector of LASTING_COLLECTOR_FAILURES) {
    const result = await deliver(
      delivery(REPOSITORIES.ukRelease, [mainUpdate(testSha(108), testSha(107))]),
      { collector, releaseAlerts: queuedReleaseAlerts("queued", "uk") },
    );

    expectFailedTreeBuild(result, 200);
    expect(requestedUrls(result.collectorRequests)).toEqual([TREE_BUILDS_URL, RELEASE_ALERTS_URL]);
    expect(result.body.release_alerts).toMatchObject({ status: "queued" });
  }
});

test("without a collector address, the release alerts are not_configured: no request is sent and no token is read", async () => {
  const result = await deliver(
    delivery(REPOSITORIES.ukRelease, [mainUpdate(testSha(110), testSha(109))]),
    { config: { collectorUrl: undefined } },
  );

  expect(result.status).toBe(200);
  expect(result.collectorRequests).toEqual([]);
  expect(result.tokenReads).toBe(0);
  expect(result.body).toEqual({
    ok: true,
    country: "uk",
    tree_build: { status: "not_configured" },
    release_alerts: { status: "not_configured" },
  });
});

test("an invalid collector address fails both requests in a 200 answer, sending neither", async () => {
  const result = await deliver(
    delivery(REPOSITORIES.ukRelease, [mainUpdate(testSha(112), testSha(111))]),
    { config: { collectorUrl: "http://collector.example" } },
  );

  expect(result.status).toBe(200);
  expect(result.collectorRequests).toEqual([]);
  expect(result.tokenReads).toBe(0);
  expect(result.body.tree_build).toMatchObject({ status: "failed" });
  expect(result.body.release_alerts).toEqual({
    status: "failed",
    detail: "MICROCOSM_TELEMETRY_COLLECTOR_URL is invalid.",
  });
});

// -- The log of each answer ------------------------------------------------------

test("the log records each answer to a delivery that starts a build, with its Webhook-Id, repository, ref and commit", async () => {
  const webhookId = "test-webhook-delivery";
  const commit = testSha(79);
  const update = delivery(REPOSITORIES.ukRelease, [mainUpdate(commit)]);
  const mainRange = `main from ${testSha(30)} to ${commit}`;
  const described =
    `Hugging Face delivery ${webhookId} for ${REPOSITORIES.ukRelease} refs/heads/main at ${commit}, ${mainRange}`;

  const collectorFailure = await deliver(
    update,
    { collector: () => new Response(COLLECTOR_REFUSAL, { status: 503 }) },
    webhookId,
  );
  expect(collectorFailure.status).toBe(503);
  expect(collectorFailure.logged).toContain(`Answered 503 to ${described}.`);
  expect(collectorFailure.answersLogged).toEqual([]);

  const releaseAlertsFailure = await deliver(
    update,
    { releaseAlerts: () => new Response(COLLECTOR_REFUSAL, { status: 503 }) },
    webhookId,
  );
  expect(releaseAlertsFailure.status).toBe(503);
  expect(releaseAlertsFailure.logged).toContain(`Answered 503 to ${described}.`);
  expect(releaseAlertsFailure.answersLogged).toEqual([]);

  // A retry or replay reuses the Webhook-Id, so its 200 follows the 503s above.
  const retried = await deliver(update, {}, webhookId);
  expect(retried.status).toBe(200);
  expect(retried.answersLogged).toEqual([
    `Answered 200 to ${described} (tree build: queued, release alerts: queued).`,
  ]);

  const lastingFailure = await deliver(
    update,
    { collector: () => new Response(COLLECTOR_REFUSAL, { status: 403 }) },
    webhookId,
  );
  expect(lastingFailure.status).toBe(200);
  expect(lastingFailure.answersLogged).toEqual([
    `Answered 200 to ${described} (tree build: failed, release alerts: queued).`,
  ]);

  const withoutId = await deliver(update);
  expect(withoutId.answersLogged).toEqual([
    `Answered 200 to Hugging Face delivery without a Webhook-Id for ${REPOSITORIES.ukRelease} refs/heads/main at ${commit}, ${mainRange} (tree build: queued, release alerts: queued).`,
  ]);
});

test("the log shows the main range a delivery covered, including an unchanged main and a new one", async () => {
  const head = testSha(85);
  const result = await deliver(
    delivery(REPOSITORIES.ukRelease, [mainUpdate(head, head)]),
    { collector: queuedTreeBuild("queued", "uk", "release") },
    "same-commit-delivery",
  );
  expect(result.answersLogged).toEqual([
    `Answered 200 to Hugging Face delivery same-commit-delivery for ${REPOSITORIES.ukRelease} refs/heads/main at ${head}, main from ${head} to ${head} (tree build: queued, release alerts: queued).`,
  ]);

  const newMain = await deliver(
    delivery(REPOSITORIES.ukRelease, [mainUpdate(head, null)]),
    { collector: queuedTreeBuild("queued", "uk", "release") },
    "new-main-delivery",
  );
  expect(newMain.answersLogged).toEqual([
    `Answered 200 to Hugging Face delivery new-main-delivery for ${REPOSITORIES.ukRelease} refs/heads/main at ${head}, main from none to ${head} (tree build: queued, release alerts: queued).`,
  ]);
});

test("the log of a delivery started by a new tag also names the main range it covered, when it has one", async () => {
  const tagCommit = testSha(82);
  const mainCommit = testSha(83);
  const result = await deliver(
    delivery(REPOSITORIES.usRelease, [newTag("microcosm-us-2026-11-18", tagCommit), mainUpdate(mainCommit)]),
    { collector: queuedTreeBuild("queued", "us", "release") },
    "tag-delivery",
  );

  expect(result.answersLogged).toEqual([
    `Answered 200 to Hugging Face delivery tag-delivery for ${REPOSITORIES.usRelease} refs/tags/microcosm-us-2026-11-18 at ${tagCommit}, main from ${testSha(30)} to ${mainCommit} (tree build: queued, release alerts: queued).`,
  ]);

  const tagOnly = await deliver(
    delivery(REPOSITORIES.beRelease, [newTag("microcosm-be-2026-11-18", tagCommit)]),
    { collector: queuedTreeBuild("already_queued", "be", "release") },
    "belgian-delivery",
  );
  expect(tagOnly.answersLogged).toEqual([
    `Answered 200 to Hugging Face delivery belgian-delivery for ${REPOSITORIES.beRelease} refs/tags/microcosm-be-2026-11-18 at ${tagCommit} (tree build: already_queued).`,
  ]);
});

test("the log of a staging delivery names its repository and commit", async () => {
  const commit = testSha(84);
  const result = await deliver(delivery(REPOSITORIES.ukStaging, [mainUpdate(commit)]), {
    collector: queuedTreeBuild("queued", "uk", "staging"),
    config: { collectorUrl: undefined },
  }, "staging-delivery");

  expect(result.answersLogged).toEqual([
    `Answered 200 to Hugging Face delivery staging-delivery for ${REPOSITORIES.ukStaging} refs/heads/main at ${commit}, main from ${testSha(30)} to ${commit} (tree build: not_configured).`,
  ]);
});

test("a delivery that starts no build logs no answer", async () => {
  const result = await deliver(
    delivery(REPOSITORIES.usStaging, [newTag("not-a-finalized-run", testSha(80))]),
  );

  expect(result.status).toBe(200);
  expect(result.answersLogged).toEqual([]);
  expect(result.logged).toEqual([]);
});

/** An answer of the given status whose body read fails with `error`. */
function bodyReadFailure(error: Error, status = 202): CollectorAnswer {
  return () =>
    new Response(
      new ReadableStream({
        start(controller) {
          controller.error(error);
        },
      }),
      { status },
    );
}

test("a network failure's log names its cause, never the request's headers or the token", async () => {
  // Node's fetch throws TypeError("fetch failed"), or "terminated" while it
  // reads a body, and names what failed only in the error's cause.
  const failures: Array<{ collector: CollectorAnswer; detail: string; cause: string }> = [
    {
      collector: () => {
        throw new TypeError("fetch failed", {
          cause: Object.assign(new Error("getaddrinfo ENOTFOUND collector.example"), {
            code: "ENOTFOUND",
          }),
        });
      },
      detail: "The collector could not be reached.",
      cause: "getaddrinfo ENOTFOUND collector.example",
    },
    {
      // A connection refused at every address: an AggregateError without a
      // message, whose code names the failure.
      collector: () => {
        throw new TypeError("fetch failed", {
          cause: Object.assign(new AggregateError([], ""), { code: "ECONNREFUSED" }),
        });
      },
      detail: "The collector could not be reached.",
      cause: "ECONNREFUSED",
    },
    {
      collector: bodyReadFailure(
        new TypeError("terminated", { cause: new Error("other side closed") }),
      ),
      detail: "The collector's HTTP 202 answer could not be read.",
      cause: "other side closed",
    },
  ];
  for (const failure of failures) {
    const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(71))]), {
      collector: failure.collector,
    });

    expectFailedTreeBuild(result, 503);
    expect(result.body.tree_build.detail).toBe(failure.detail);
    const logged = result.logged.join("\n");
    expect(logged).toContain(failure.cause);
    expect(logged.toLowerCase()).not.toContain("authorization");
    expect(logged).not.toContain("Bearer");
    // The answer keeps its fixed sentence.
    expect(result.text).not.toContain(failure.cause);
  }
});

test("a 202 whose body is not the collector's queued answer is a failed tree build answered 200", async () => {
  const unreadable: CollectorAnswer[] = [
    () => new Response(COLLECTOR_REFUSAL, { status: 202 }),
    () => Response.json({ status: COLLECTOR_REFUSAL, task_id: "x", not_before: NOT_BEFORE }, { status: 202 }),
    () => Response.json({ status: "queued" }, { status: 202 }),
  ];
  for (const answer of unreadable) {
    const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(53))]), {
      collector: answer,
    });

    expectFailedTreeBuild(result, 200);
  }
});

test("the collector's answer is logged with at most 200 characters of its body", async () => {
  const longBody = "z".repeat(1_000);
  const answers: CollectorAnswer[] = [
    () => new Response(longBody, { status: 422 }),
    () => new Response(longBody, { status: 202 }),
  ];
  for (const answer of answers) {
    const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(67))]), {
      collector: answer,
    });

    expectFailedTreeBuild(result, 200);
    const logged = result.logged.join("\n");
    expect(logged).toContain("z".repeat(200));
    expect(logged).not.toContain("z".repeat(201));
    expect(result.text).not.toContain("z".repeat(10));
  }
});

test("a 202 whose body cannot be read is a failed tree build answered 503", async () => {
  const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(68))]), {
    collector: bodyReadFailure(new TypeError("terminated")),
  });

  expectFailedTreeBuild(result, 503);
  expect(result.body.tree_build.detail).toBe("The collector's HTTP 202 answer could not be read.");
  expect(result.logged.some((entry) => entry.includes("terminated"))).toBe(true);
});

test("when an error answer's body cannot be read, its status decides whether the delivery is retried", async () => {
  const cases: Array<[number, 200 | 503]> = [[404, 200], [503, 503]];
  for (const [code, expectedStatus] of cases) {
    const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(78))]), {
      collector: bodyReadFailure(new TypeError("terminated"), code),
    });

    expectFailedTreeBuild(result, expectedStatus);
    expect(result.body.tree_build.detail).toBe(`The collector's HTTP ${code} answer could not be read.`);
  }

  // A timeout while reading a refusal's body is still decided by the refusal.
  const timedOut = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(81))]), {
    collector: bodyReadFailure(new DOMException("The operation timed out.", "TimeoutError"), 404),
  });
  expectFailedTreeBuild(timedOut, 200);
  expect(timedOut.body.tree_build.detail).toBe("The collector did not answer within 15 seconds.");
});

const TREE_BUILD_TIME_LIMIT_MS = 15_000;

/**
 * A response body that never arrives. As with fetch, aborting the request's
 * signal errors the body being read, with the signal's reason.
 */
function bodyThatNeverArrives(signal: AbortSignal | null | undefined): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      signal?.addEventListener("abort", () => controller.error(signal.reason), { once: true });
    },
  });
}

async function runPendingContinuations() {
  for (let turn = 0; turn < 50; turn += 1) await Promise.resolve();
}

/**
 * Turns the real clock back on and restores console.error after a
 * deliverAtTimeLimit call, or null when none is pending. The call's finally
 * block runs it when the test's wait settles. A test that waits until Bun's
 * per-test timeout never reaches that block, so the afterEach below runs it
 * instead, and the tests after it in the same process see the real clock and
 * the real console.error.
 */
let restoreAfterTimeLimitDelivery: (() => void) | null = null;

afterEach(() => {
  restoreAfterTimeLimitDelivery?.();
});

/**
 * One delivery on Bun's fake clock, which also moves AbortSignal.timeout.
 * The collector request's time limit starts with its token read. From the
 * moment `readToken` is called, the clock moves one second at a time to 1 ms
 * before the limit, where the answer must still be pending, and then to the
 * limit.
 */
async function deliverAtTimeLimit(
  payload: unknown,
  options: { readToken: () => Promise<string>; collector?: CollectorAnswer },
) {
  let markTokenReadStarted!: () => void;
  const tokenReadStarted = new Promise<void>((resolve) => {
    markTokenReadStarted = resolve;
  });
  const webhook = collectorWebhook({
    collector: options.collector,
    vercelOidcToken: () => {
      markTokenReadStarted();
      return options.readToken();
    },
  });
  const logged = spyOn(console, "error").mockImplementation(() => {});
  const answerLog = spyOn(console, "info").mockImplementation(() => {});
  jest.useFakeTimers();
  let restored = false;
  // Runs once, from the finally block or from afterEach, whichever comes
  // first, so a timed-out call's late finally never undoes a later call.
  const restore = () => {
    if (restored) return;
    restored = true;
    if (restoreAfterTimeLimitDelivery === restore) restoreAfterTimeLimitDelivery = null;
    jest.useRealTimers();
    logged.mockRestore();
    answerLog.mockRestore();
  };
  restoreAfterTimeLimitDelivery = restore;
  try {
    let answered = false;
    const answer = webhook.POST(request(payload));
    void answer.then(() => {
      answered = true;
    });
    await tokenReadStarted;
    for (let elapsed = 0; elapsed < TREE_BUILD_TIME_LIMIT_MS - 1; ) {
      const step = Math.min(1_000, TREE_BUILD_TIME_LIMIT_MS - 1 - elapsed);
      jest.advanceTimersByTime(step);
      elapsed += step;
      await runPendingContinuations();
    }
    const answeredBeforeLimit = answered;
    jest.advanceTimersByTime(1);
    const response = await answer;
    const text = await response.text();
    return {
      answeredBeforeLimit,
      status: response.status,
      text,
      body: JSON.parse(text),
      collectorRequests: webhook.collectorRequests,
      tokenReads: webhook.tokenReads(),
      logged: logged.mock.calls.map((call) => call.map(String).join(" ")),
      answersLogged: answerLog.mock.calls.map((call) => call.map(String).join(" ")),
    };
  } finally {
    restore();
  }
}

test("the 15-second time limit covers the Vercel OIDC token read: a read that never settles is a failed tree build answered 200", async () => {
  const result = await deliverAtTimeLimit(
    delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(69))]),
    { readToken: () => new Promise<string>(() => {}) },
  );

  expect(result.answeredBeforeLimit).toBe(false);
  expectFailedTreeBuild(result, 200);
  expect(result.body.tree_build.detail).toBe("The Vercel OIDC token could not be read.");
  expect(result.collectorRequests).toEqual([]);
});

test("one 15-second time limit covers the token read and the collector's 202 answer together: after a 5-second token read, a body that never arrives is a failed tree build answered 503", async () => {
  const result = await deliverAtTimeLimit(
    delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(70))]),
    {
      readToken: () => new Promise<string>((resolve) => setTimeout(() => resolve(OIDC_TOKEN), 5_000)),
      collector: (init) =>
        new Response(bodyThatNeverArrives(init.signal), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        }),
    },
  );

  // The answer comes 15 seconds after the token read began, not 15 seconds
  // after the request was sent.
  expect(result.answeredBeforeLimit).toBe(false);
  expectFailedTreeBuild(result, 503);
  expect(result.body.tree_build.detail).toBe("The collector did not answer within 15 seconds.");
  expect(result.collectorRequests).toHaveLength(1);
});

test("a failed Vercel OIDC token read is a failed tree build answered 200, with no collector request", async () => {
  const failedReads: Array<() => Promise<string>> = [
    async () => {
      throw new Error("The 'x-vercel-oidc-token' header is missing from the request.");
    },
    async () => "",
  ];
  for (const vercelOidcToken of failedReads) {
    const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(54))]), {
      vercelOidcToken,
    });

    expect(result.collectorRequests).toEqual([]);
    expectFailedTreeBuild(result, 200);
  }
});

test("an invalid collector address is a failed tree build answered 200 on every delivery", async () => {
  const invalidAddress = "http://collector.example";
  const webhook = collectorWebhook({ config: { collectorUrl: invalidAddress } });
  const logged = spyOn(console, "error").mockImplementation(() => {});
  try {
    for (const commit of [testSha(55), testSha(56)]) {
      const response = await webhook.POST(
        request(delivery(REPOSITORIES.usStaging, [mainUpdate(commit)])),
      );
      const text = await response.text();
      const body = JSON.parse(text);

      expect(response.status).toBe(200);
      expect(body.tree_build).toMatchObject({ status: "failed" });
      expect(text).not.toContain(invalidAddress);
    }
    expect(webhook.collectorRequests).toEqual([]);
    expect(webhook.tokenReads()).toBe(0);
    expect(logged.mock.calls).toHaveLength(2);
  } finally {
    logged.mockRestore();
  }
});

test("without a collector address, no collector request is sent and the answer's tree build is not_configured", async () => {
  const result = await deliver(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(57))]), {
    config: { collectorUrl: undefined },
  });

  expect(result.status).toBe(200);
  expect(result.collectorRequests).toEqual([]);
  expect(result.tokenReads).toBe(0);
  expect(result.body).toEqual({
    ok: true,
    country: "us",
    tree_build: { status: "not_configured" },
  });
  expect(result.logged).toEqual([]);
});

test("deliveries that start no build send no collector request", async () => {
  const webhook = collectorWebhook();
  const noBuild: Array<[unknown, Record<string, unknown>]> = [
    // An unregistered repository.
    [
      delivery("someone/unregistered", [mainUpdate(testSha(60))]),
      { ok: true },
    ],
    // No new tag and no main update.
    [
      delivery(REPOSITORIES.usRelease, [
        { ref: "refs/heads/other", oldSha: testSha(61), newSha: testSha(62) },
        { ref: "refs/tags/moved", oldSha: testSha(63), newSha: testSha(64) },
      ]),
      { ok: true },
    ],
    // A staging repository's new tag starts no build.
    [
      delivery(REPOSITORIES.usStaging, [newTag("not-a-finalized-run", testSha(65))]),
      { ok: true, country: "us" },
    ],
  ];
  for (const [payload, answer] of noBuild) {
    const response = await webhook.POST(request(payload));
    expect(response.status).toBe(200);
    expect(await response.text()).toBe(JSON.stringify(answer));
  }
  expect(webhook.collectorRequests).toEqual([]);
  expect(webhook.tokenReads()).toBe(0);

  // The same webhook sends one for a delivery that starts a build, so the
  // checks above are not met merely because it never sends any.
  await webhook.POST(request(delivery(REPOSITORIES.usStaging, [mainUpdate(testSha(66))])));
  expect(webhook.collectorRequests).toHaveLength(1);
});
