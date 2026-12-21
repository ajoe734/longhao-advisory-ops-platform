import type { M07Api, Versioned } from "./api";
import type { ReportVersion, SignatureSession, SigningPreview } from "./types";

export interface SigningContext {
  api: Pick<M07Api, "previewSigning" | "requestSignature">;
  actorId: string;
  signerDisplayName: string;
  credentialId: string;
  reportVersionId: string;
  reviewed: Versioned<ReportVersion>;
}

export interface SigningReview {
  readonly qualification: SigningPreview["qualification"];
  // Bind the confirmation callback to this particular review, even on a same-version reload.
  submit(confirmed: boolean, key: string): Promise<Versioned<SignatureSession>>;
}

function snapshot({ actorId, signerDisplayName, credentialId, reportVersionId, reviewed }: SigningContext) {
  return JSON.stringify([actorId, signerDisplayName, credentialId, reportVersionId, reviewed]);
}

export class SigningPreviewSession {
  private generation = 0;

  // Read the current authenticated screen context, not a closure over the initial render.
  constructor(private readonly current: () => SigningContext | null) {}

  invalidate() {
    this.generation++;
  }

  // A superseded lookup (including a late failure) has no UI update to apply.
  async preview(): Promise<SigningReview | null> {
    const generation = ++this.generation;
    const context = this.current();
    if (!context) return null;
    const { api, actorId, credentialId, reportVersionId } = context;
    const original = snapshot(context);
    const reviewed = structuredClone(context.reviewed);
    const row = reviewed.value;
    const validUntil = Date.parse(row.valid_until);
    if (!actorId.trim() || !credentialId.trim() || row.id !== reportVersionId ||
        !Number.isFinite(validUntil) || Date.now() >= validUntil ||
        row.state !== "ready_to_sign" || !row.allowed_actions.includes("request_analyst_signature") ||
        !row.required_review_ids.length) return null;

    const active = () => {
      if (generation !== this.generation) return false;
      const live = this.current();
      if (live && live.api === api && snapshot(live) === original && Date.now() < validUntil) return true;
      this.invalidate();
      return false;
    };

    let qualification: SigningPreview["qualification"];
    try {
      const result = await api.previewSigning(reviewed, actorId, credentialId);
      qualification = result.value.qualification;
    } catch (failure) {
      if (!active()) return null;
      throw failure;
    }
    if (!active()) return null;

    return {
      get qualification() {
        return active() ? qualification : "unknown";
      },
      submit: async (confirmed, key) => {
        if (!active() || qualification !== "valid" || confirmed !== true) {
          throw new Error("請重新核對簽署資格並確認已閱版本。");
        }
        // Consume consent synchronously. The API owns dispatch, original storage and recovery.
        this.invalidate();
        return api.requestSignature(row.id, reviewed.etag, {
          report_content_sha256: row.report_content_sha256,
          bundle_manifest_sha256: row.bundle_manifest_sha256,
          credential_id: credentialId,
          required_review_ids: row.required_review_ids,
          signing_intent_confirmed: true,
        }, key);
      },
    };
  }
}
