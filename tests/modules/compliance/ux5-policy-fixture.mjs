// Complete synthetic assessment and its native form fields for S18.3.
export const assessment = {
  change_source: { type: "product_decision", ref: "decision-synthetic" },
  applies: true,
  impacts: ["policy", "contract", "disclosure", "permission", "rule", "training"].map(area => ({
    area, affected: area === "contract", reference: `UC-18/${area}/v1`, detail: "合成逐項判斷",
  })),
};

export const assessmentFields = {
  source_type: assessment.change_source.type, source_ref: assessment.change_source.ref, applies: "yes",
  ...Object.fromEntries(assessment.impacts.flatMap(({ area, affected, reference, detail }) => [
    [`${area}_affected`, affected ? "yes" : "no"], [`${area}_reference`, reference], [`${area}_detail`, detail],
  ])),
};
