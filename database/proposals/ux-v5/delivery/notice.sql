-- Apply after persistence.sql, in the same release as the M09 consumer.
BEGIN;
ALTER TABLE delivery.message
  DROP CONSTRAINT message_tenant_id_publication_id_recipient_id_channel_key,
  DROP CONSTRAINT m09_message_purpose_ck,
  ADD CONSTRAINT m09_message_purpose_ck CHECK (
    purpose IN ('service','marketing') OR
    (purpose IN ('withdrawn_notice','corrected_notice')
      AND replaces_delivery_id IS NOT NULL AND channel='legendflow')
  );
CREATE UNIQUE INDEX m09_original_recipient_channel
  ON delivery.message (tenant_id, publication_id, recipient_id, channel)
  WHERE purpose IN ('service','marketing');
CREATE UNIQUE INDEX m09_notice_recipient
  ON delivery.message (tenant_id, publication_id, recipient_id, purpose)
  WHERE purpose IN ('withdrawn_notice','corrected_notice');
COMMIT;
