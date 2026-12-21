import { timingSafeEqual } from "node:crypto";

import { getVercelOidcToken } from "@vercel/oidc";
import { NextResponse } from "next/server";

import type { MicrocosmCountry } from "@policyengine/calibration-tree/countries";
import type {
  CollectorAddress,
  HfWebhookConfig,
  WebhookRepositoryRegistration,
} from "./hf-webhook-config";

interface UpdatedRef {
  ref: string;
  oldSha: string | null;
  newSha: string | null;
}

interface WebhookPayload {
  repo?: { name?: string };
  updatedRefs?: UpdatedRef[];
}

type FetchImplementation = (
  input: string | URL | Request,
  init?: RequestInit,
) => Promise<Response>;

export interface HfWebhookHandlerDependencies {
  /** The collector's calibration-tree build and release-alert requests. */
  fetch: FetchImplementation;
  /**
   * The deployment's Vercel OIDC token, which the collector checks. Called
   * inside the request handler for each collector request, never when the
   * handler is created; getVercelOidcToken (@vercel/oidc) unless given.
   * Called directly rather than through lib/server/vercel-oidc.ts, which
   * imports "server-only": Next.js supplies that module and the test preload
   * replaces it, but reviewed-repository-import.test.ts runs this route in a
   * plain `bun run` child process, which could not load it.
   */
  vercelOidcToken: () => Promise<string>;
}

/**
 * The body of the collector's POST /v1/calibration-tree-builds
 * (microcosm-collector#66, TreeBuildRequestBody).
 */
interface TreeBuildRequestBody {
  country: MicrocosmCountry;
  kind: WebhookRepositoryRegistration["kind"];
  hf_repo: string;
  hf_ref?: string;
  hf_commit?: string;
}

/**
 * The body of the collector's POST /v1/release-alerts (tracker task 6b · 15):
 * one update of a release repository's main. The collector compares the
 * repository's releases.json at the two commits and posts the changes to the
 * country's Slack channel, if its settings give the country one.
 * `old_commit` is null when main had no commit before the update.
 */
interface ReleaseAlertsRequestBody {
  country: MicrocosmCountry;
  hf_repo: string;
  old_commit: string | null;
  new_commit: string;
}

/**
 * What became of a collector request: the answer's tree_build or
 * release_alerts. A queued tree build carries the time its run starts; a
 * release-alert job runs at once, and its answer has no such time.
 */
type CollectorRequestOutcome =
  | { status: "queued" | "already_queued"; task_id: string; not_before?: string }
  | { status: "failed"; detail: string }
  | { status: "not_configured" };

/** The answer's release_alerts: the request's outcome, or why none was sent. */
type ReleaseAlertsOutcome = CollectorRequestOutcome | { status: "not_sent"; detail: string };

/**
 * A collector request's outcome, and whether Hugging Face should retry the
 * delivery for it: true for a failure that a later attempt may not repeat.
 */
interface CollectorRequestResult<Outcome = CollectorRequestOutcome> {
  outcome: Outcome;
  retry: boolean;
}

/** One kind of collector request: its path, its 202 answer, and how its failures are named. */
interface CollectorRequestKind {
  path: string;
  /** Starts the log entry of a failure. */
  logName: string;
  /** What the collector's 202 answer queues, for the answer of one that is not that. */
  queued: string;
  /** The 202 answer must carry `not_before`, which the outcome copies. */
  answerHasNotBefore: boolean;
}

const TREE_BUILD_REQUEST: CollectorRequestKind = {
  path: "/v1/calibration-tree-builds",
  logName: "Calibration tree build request",
  queued: "a queued build",
  answerHasNotBefore: true,
};

// The collector answers {status, task_id, country}: its job runs at once.
const RELEASE_ALERTS_REQUEST: CollectorRequestKind = {
  path: "/v1/release-alerts",
  logName: "Release alert request",
  queued: "a queued release-alert job",
  answerHasNotBefore: false,
};

const COMMIT_SHA = /^[0-9a-f]{40}$/;
// The collector's pattern for hf_ref. It only records hf_ref and hf_commit,
// and refuses the whole request when either breaks its pattern (COMMIT_SHA
// for hf_commit), so a value that does is left out instead.
const COLLECTOR_HF_REF = /^refs\/(heads|tags)\/[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$/;
const COLLECTOR_TIMEOUT_DETAIL = "The collector did not answer within 15 seconds.";
const RETRY_LOG_NOTE = "answering 503 so that Hugging Face retries the delivery";
const TREE_BUILD_RETRY_DETAIL = "Unable to queue the calibration tree build; retry the delivery.";
const RELEASE_ALERTS_RETRY_DETAIL =
  "Unable to ask the collector to post the release alerts; retry the delivery.";
const MALFORMED_COMMIT_DETAIL =
  "A commit of the main update is not 40 lower-case hexadecimal characters, so the collector was not asked for release alerts.";

const errorMessage = (error: unknown) => (error instanceof Error ? error.message : String(error));

const TAG_PREFIX = "refs/tags/";
const MAIN_BRANCH_REF = "refs/heads/main";

function secretOk(request: Request, expected: string | undefined): boolean {
  if (!expected) return false;
  const provided =
    request.headers.get("x-webhook-secret") ??
    new URL(request.url).searchParams.get("secret") ??
    "";
  const a = Buffer.from(provided);
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

/**
 * Names a delivery in the log of its answer. Hugging Face reuses a delivery's
 * Webhook-Id for its retries and replays, so the latest entry for an ID is the
 * delivery's latest answer. A delivery that updates main also names the range
 * of main commits it covered.
 */
function describeDelivery(
  request: Request,
  repo: string,
  trigger: UpdatedRef,
  mainUpdate: UpdatedRef | undefined,
): string {
  const webhookId = request.headers.get("webhook-id");
  const mainRange = mainUpdate
    ? `, main from ${mainUpdate.oldSha ?? "none"} to ${mainUpdate.newSha}`
    : "";
  return (
    `Hugging Face delivery ${webhookId ?? "without a Webhook-Id"} ` +
    `for ${repo} ${trigger.ref} at ${trigger.newSha}${mainRange}`
  );
}

function treeBuildRequestBody(
  registration: WebhookRepositoryRegistration,
  trigger: UpdatedRef,
): TreeBuildRequestBody {
  return {
    country: registration.country,
    kind: registration.kind,
    // As configured: the delivery's spelling may differ in letter case, and
    // the collector compares names exactly.
    hf_repo: registration.repo,
    ...(COLLECTOR_HF_REF.test(trigger.ref) ? { hf_ref: trigger.ref } : {}),
    ...(trigger.newSha && COMMIT_SHA.test(trigger.newSha)
      ? { hf_commit: trigger.newSha }
      : {}),
  };
}

/**
 * Logs a failed collector request and gives its result. `detail` is a fixed
 * sentence for the answer; only the log carries the cause, which never
 * includes the token. `retry` says that the failure may pass, so the webhook
 * answers 503 for it.
 */
function failedRequest(
  kind: CollectorRequestKind,
  detail: string,
  cause: string,
  retry = false,
): CollectorRequestResult {
  console.error(
    `${kind.logName} to the collector failed${retry ? `; ${RETRY_LOG_NOTE}` : ""}: ${cause}`,
  );
  return { outcome: { status: "failed", detail }, retry };
}

/** The collector's statuses that may pass: 5xx and 429. */
const statusMayPass = (status: number) => status >= 500 || status === 429;

/**
 * An error's message, followed by its cause's. Node's fetch throws
 * TypeError("fetch failed"), or "terminated" while it reads a body, and
 * names what failed (DNS resolution, the connection or TLS) only in its
 * cause; a cause without a message, such as the AggregateError of a
 * connection refused at every address, is named by its code. Only messages
 * and codes are used, never the request's headers.
 */
function messageWithCause(error: unknown): string {
  const message = errorMessage(error);
  const cause = error instanceof Error ? error.cause : undefined;
  let causeText = "";
  if (cause instanceof Error) {
    const { code } = cause as { code?: unknown };
    causeText = cause.message || (typeof code === "string" ? code : cause.name);
  } else if (typeof cause === "string") {
    causeText = cause;
  }
  return causeText ? `${message} (cause: ${causeText})` : message;
}

const isTimeout = (error: unknown) =>
  typeof error === "object" &&
  error !== null &&
  (error as { name?: unknown }).name === "TimeoutError";

/**
 * The result of the collector's 202 answer, or null when it is not a queued
 * request of `kind`.
 */
function queuedRequest(kind: CollectorRequestKind, text: string): CollectorRequestResult | null {
  let answer: unknown;
  try {
    answer = JSON.parse(text);
  } catch {
    return null;
  }
  if (!answer || typeof answer !== "object" || Array.isArray(answer)) return null;
  const { status, task_id: taskId, not_before: notBefore } = answer as Record<string, unknown>;
  if (status !== "queued" && status !== "already_queued") return null;
  if (typeof taskId !== "string" || !taskId) return null;
  if (!kind.answerHasNotBefore) return { outcome: { status, task_id: taskId }, retry: false };
  if (typeof notBefore !== "string" || !notBefore) return null;
  return { outcome: { status, task_id: taskId, not_before: notBefore }, retry: false };
}

/** A promise that rejects with the signal's reason once it aborts. */
function rejectionOnAbort(signal: AbortSignal): Promise<never> {
  return new Promise((_, reject) => {
    if (signal.aborted) reject(signal.reason);
    else signal.addEventListener("abort", () => reject(signal.reason), { once: true });
  });
}

/**
 * Sends one request to the collector with the deployment's Vercel OIDC token,
 * read for this request. One 15-second deadline covers the token read, the
 * request and its answer, so a token read that never settles holds the
 * webhook's answer no longer than a slow collector would.
 * Never throws: a request that cannot be sent or is not answered 202 is
 * logged and gives a failed outcome. The failure may pass, and is retried,
 * when the collector answers 5xx or 429, cannot be reached, or does not finish
 * answering within the deadline, and when the body of a 202 cannot be read.
 * The others are lasting: a refusal, an answer that is not a queued request,
 * an invalid address and a token that cannot be read.
 */
async function requestFromCollector(
  kind: CollectorRequestKind,
  body: TreeBuildRequestBody | ReleaseAlertsRequestBody,
  collector: CollectorAddress | undefined,
  readVercelOidcToken: () => Promise<string>,
  fetchImplementation: FetchImplementation,
): Promise<CollectorRequestResult> {
  if (!collector) return { outcome: { status: "not_configured" }, retry: false };
  if ("problem" in collector) {
    return failedRequest(
      kind,
      "MICROCOSM_TELEMETRY_COLLECTOR_URL is invalid.",
      `MICROCOSM_TELEMETRY_COLLECTOR_URL is invalid, so no request was sent: ${collector.problem}`,
    );
  }
  const deadline = AbortSignal.timeout(15_000);
  const tokenDetail = "The Vercel OIDC token could not be read.";
  let token: string;
  try {
    token = await Promise.race([readVercelOidcToken(), rejectionOnAbort(deadline)]);
  } catch (error) {
    return failedRequest(
      kind,
      tokenDetail,
      `the Vercel OIDC token could not be read, so no request was sent: ${errorMessage(error)}`,
    );
  }
  if (!token) {
    return failedRequest(kind, tokenDetail, "the Vercel OIDC token is empty, so no request was sent.");
  }
  let response: Response;
  try {
    response = await fetchImplementation(`${collector.baseUrl}${kind.path}`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
      signal: deadline,
    });
  } catch (error) {
    return failedRequest(
      kind,
      isTimeout(error) ? COLLECTOR_TIMEOUT_DETAIL : "The collector could not be reached.",
      messageWithCause(error),
      true,
    );
  }
  // The deadline also covers the answer's body.
  let text: string;
  try {
    text = await response.text();
  } catch (error) {
    return failedRequest(
      kind,
      isTimeout(error)
        ? COLLECTOR_TIMEOUT_DETAIL
        : `The collector's HTTP ${response.status} answer could not be read.`,
      `the collector's ${response.status} answer could not be read: ${messageWithCause(error)}`,
      response.status === 202 || statusMayPass(response.status),
    );
  }
  if (response.status !== 202) {
    return failedRequest(
      kind,
      `The collector answered HTTP ${response.status}.`,
      `the collector answered ${response.status}: ${text.slice(0, 200)}`,
      statusMayPass(response.status),
    );
  }
  return (
    queuedRequest(kind, text) ??
    failedRequest(
      kind,
      `The collector's HTTP 202 answer is not ${kind.queued}.`,
      `the collector's 202 answer is not ${kind.queued}: ${text.slice(0, 200)}`,
    )
  );
}

/**
 * Asks the collector to post the release alerts of one update of a release
 * repository's main: `old_commit` null for a main that had no commit before
 * it. An update with a commit the collector's pattern refuses is logged and
 * sends no request, since the collector would refuse the whole request.
 */
async function requestReleaseAlerts(
  registration: WebhookRepositoryRegistration,
  update: UpdatedRef,
  collector: CollectorAddress | undefined,
  readVercelOidcToken: () => Promise<string>,
  fetchImplementation: FetchImplementation,
): Promise<CollectorRequestResult<ReleaseAlertsOutcome>> {
  const notSent = (detail: string): CollectorRequestResult<ReleaseAlertsOutcome> => {
    console.warn(`${detail} (${registration.repo})`);
    return { outcome: { status: "not_sent", detail }, retry: false };
  };
  const { oldSha, newSha } = update;
  if ((oldSha != null && !COMMIT_SHA.test(oldSha)) || newSha == null || !COMMIT_SHA.test(newSha)) {
    return notSent(MALFORMED_COMMIT_DETAIL);
  }
  return requestFromCollector(
    RELEASE_ALERTS_REQUEST,
    {
      country: registration.country,
      // As configured, as for the tree-build request.
      hf_repo: registration.repo,
      old_commit: oldSha,
      new_commit: newSha,
    },
    collector,
    readVercelOidcToken,
    fetchImplementation,
  );
}

export function createHfWebhookHandler(
  config: HfWebhookConfig,
  dependencies: Partial<HfWebhookHandlerDependencies> = {},
) {
  const fetchImplementation =
    dependencies.fetch ??
    ((input: string | URL | Request, init?: RequestInit) =>
      globalThis.fetch(input, init));
  const readVercelOidcToken =
    dependencies.vercelOidcToken ?? (() => getVercelOidcToken());

  return async function handleHfWebhook(request: Request) {
    if (!secretOk(request, config.secret)) {
      return NextResponse.json(
        { detail: "Invalid webhook secret" },
        { status: 401 },
      );
    }

    let payload: WebhookPayload;
    try {
      payload = (await request.json()) as WebhookPayload;
    } catch {
      return NextResponse.json({ detail: "Invalid JSON" }, { status: 400 });
    }

    const repo = payload.repo?.name ?? "";
    const registration = config.repositories.get(repo.toLowerCase()) ?? null;
    const updatedRefs = payload.updatedRefs ?? [];
    const newTagRefs = updatedRefs.filter(
      (updatedRef) =>
        updatedRef.ref?.startsWith(TAG_PREFIX) &&
        updatedRef.oldSha == null &&
        updatedRef.newSha,
    );
    const hasNewTag = newTagRefs.some(
      (updatedRef) => updatedRef.ref.length > TAG_PREFIX.length,
    );
    const mainUpdates = updatedRefs.filter(
      (updatedRef) =>
        updatedRef.ref === MAIN_BRANCH_REF && Boolean(updatedRef.newSha),
    );

    if (!registration || (!hasNewTag && mainUpdates.length === 0)) {
      return NextResponse.json({ ok: true });
    }

    const { country } = registration;
    // The update that starts this delivery's calibration-tree build: a staging
    // repository's last main update; a release repository's newest new tag,
    // else its last main update. Without one, the delivery starts none.
    const mainUpdate = mainUpdates.at(-1);
    const tagUpdate = registration.kind === "release" ? newTagRefs.at(-1) : undefined;
    const trigger = registration.kind === "staging" ? mainUpdate : tagUpdate ?? mainUpdate;
    const deliveryDescription = trigger
      ? describeDelivery(request, registration.repo, trigger, mainUpdate)
      : null;

    // The tree-build request comes first. A failure of it that may pass
    // answers 503 before the release-alert request is sent, and Hugging Face's
    // retry of the delivery sends the delivery's requests again. Repeating
    // either is safe: the
    // collector answers already_queued to a build request of the same country
    // and kind within its 10-minute window, and a later run builds only what
    // is missing. Its release-alert task is named after the country and the
    // two commits, so a repeat posts nothing twice while Cloud Tasks still
    // reserves that name, which it does for a while after the task has run.
    // A lasting failure is logged, reported in the answer, and stops nothing.
    const treeBuild = trigger
      ? await requestFromCollector(
          TREE_BUILD_REQUEST,
          treeBuildRequestBody(registration, trigger),
          config.collector,
          readVercelOidcToken,
          fetchImplementation,
        )
      : null;
    // A delivery that starts no build answers without tree_build.
    const treeBuildAnswer = treeBuild ? { tree_build: treeBuild.outcome } : {};
    if (treeBuild?.retry) {
      console.error(`Answered 503 to ${deliveryDescription}.`);
      return NextResponse.json(
        { detail: TREE_BUILD_RETRY_DETAIL, ...treeBuildAnswer },
        { status: 503 },
      );
    }

    // Each update of a release repository's main asks the collector to post
    // its Slack release alerts. The collector holds the Slack settings, so
    // every country's release repository asks, and the collector posts only
    // where a country has a channel. New tags get no alert of their own:
    // releases.json records every build.
    const releaseAlerts =
      registration.kind === "release" && mainUpdate
        ? await requestReleaseAlerts(
            registration,
            mainUpdate,
            config.collector,
            readVercelOidcToken,
            fetchImplementation,
          )
        : null;
    const releaseAlertsAnswer = releaseAlerts ? { release_alerts: releaseAlerts.outcome } : {};
    if (releaseAlerts?.retry) {
      console.error(`Answered 503 to ${deliveryDescription}.`);
      return NextResponse.json(
        { detail: RELEASE_ALERTS_RETRY_DETAIL, ...treeBuildAnswer, ...releaseAlertsAnswer },
        { status: 503 },
      );
    }

    if (deliveryDescription) {
      const outcomes = [
        `tree build: ${treeBuild?.outcome.status}`,
        ...(releaseAlerts ? [`release alerts: ${releaseAlerts.outcome.status}`] : []),
      ];
      console.info(`Answered 200 to ${deliveryDescription} (${outcomes.join(", ")}).`);
    }
    return NextResponse.json({
      ok: true,
      country,
      ...treeBuildAnswer,
      ...releaseAlertsAnswer,
    });
  };
}
