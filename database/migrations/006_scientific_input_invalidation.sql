-- Invalidate checked results when any scientific input/run metadata changes.
-- This migration is additive; migrations 001-005 remain immutable.

CREATE OR REPLACE FUNCTION cellgemma.mark_run_for_revalidation(
    p_run_id BIGINT,
    p_reason TEXT
)
RETURNS VOID
LANGUAGE plpgsql
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM cellgemma.analysis_runs
        WHERE run_id = p_run_id AND result_fingerprint IS NOT NULL
    ) AND NOT EXISTS (
        SELECT 1 FROM cellgemma.analysis_run_validations
        WHERE run_id = p_run_id AND status = 'passed'
    ) THEN
        RETURN;
    END IF;

    UPDATE cellgemma.analysis_runs
       SET result_fingerprint = NULL,
           response_validation_status = CASE
               WHEN finish_reason = 'length' THEN 'incomplete'
               ELSE 'not_checked'
           END,
           numeric_reconstruction_status = 'not_run',
           is_complete = FALSE,
           error_summary = 'Previously checked result invalidated: ' || p_reason
     WHERE run_id = p_run_id;

    UPDATE cellgemma.analysis_run_validations
       SET status = 'failed',
           discrepancies = COALESCE(discrepancies, '[]'::jsonb)
               || jsonb_build_array(jsonb_build_object('reason', p_reason))
     WHERE run_id = p_run_id;
END;
$$;

-- The 005 row triggers also fire while the inference writer initially populates
-- an unvalidated run. Invalidate only after a fingerprint or passed validation exists.
CREATE OR REPLACE FUNCTION cellgemma.invalidate_run_validation_after_result_change()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    affected_run_id BIGINT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        affected_run_id := OLD.run_id;
    ELSE
        affected_run_id := NEW.run_id;
    END IF;

    IF EXISTS (
        SELECT 1 FROM cellgemma.analysis_runs
        WHERE run_id = affected_run_id AND result_fingerprint IS NOT NULL
    ) OR EXISTS (
        SELECT 1 FROM cellgemma.analysis_run_validations
        WHERE run_id = affected_run_id AND status = 'passed'
    ) THEN
        PERFORM cellgemma.mark_run_for_revalidation(
            affected_run_id,
            'result_rows_changed_after_validation'
        );
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION cellgemma.invalidate_after_run_metadata_change()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.result_fingerprint IS NOT NULL
       AND ROW(
           OLD.condition_id, OLD.status, OLD.attempt_kind, OLD.attempt_reason,
           OLD.input_tokens, OLD.model_name, OLD.model_revision,
           OLD.prompt_template_id, OLD.prompt_text, OLD.prompt_sha256,
           OLD.model_parameters, OLD.max_new_tokens, OLD.generated_tokens,
           OLD.finish_reason, OLD.raw_model_response, OLD.source_fingerprint,
           OLD.source_scale, OLD.mean_global_dataset, OLD.decoder_name,
           OLD.decoder_revision, OLD.decoder_compatibility_status,
           OLD.response_validation_status, OLD.numeric_reconstruction_status,
           OLD.is_complete, OLD.metadata
       ) IS DISTINCT FROM ROW(
           NEW.condition_id, NEW.status, NEW.attempt_kind, NEW.attempt_reason,
           NEW.input_tokens, NEW.model_name, NEW.model_revision,
           NEW.prompt_template_id, NEW.prompt_text, NEW.prompt_sha256,
           NEW.model_parameters, NEW.max_new_tokens, NEW.generated_tokens,
           NEW.finish_reason, NEW.raw_model_response, NEW.source_fingerprint,
           NEW.source_scale, NEW.mean_global_dataset, NEW.decoder_name,
           NEW.decoder_revision, NEW.decoder_compatibility_status,
           NEW.response_validation_status, NEW.numeric_reconstruction_status,
           NEW.is_complete, NEW.metadata
       )
    THEN
        NEW.result_fingerprint := NULL;
        NEW.response_validation_status := CASE
            WHEN NEW.finish_reason = 'length' THEN 'incomplete'
            ELSE 'not_checked'
        END;
        NEW.numeric_reconstruction_status := 'not_run';
        NEW.is_complete := FALSE;
        NEW.error_summary := 'Previously checked result invalidated: run metadata changed.';

        UPDATE cellgemma.analysis_run_validations
           SET status = 'failed',
               discrepancies = COALESCE(discrepancies, '[]'::jsonb)
                   || jsonb_build_array(jsonb_build_object(
                       'reason', 'run_metadata_changed_after_validation'
                   ))
         WHERE run_id = OLD.run_id;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_invalidate_run_metadata_change ON cellgemma.analysis_runs;
CREATE TRIGGER trg_invalidate_run_metadata_change
BEFORE UPDATE OF
    condition_id, status, attempt_kind, attempt_reason, input_tokens,
    model_name, model_revision, prompt_template_id,
    prompt_text, prompt_sha256, model_parameters, max_new_tokens, generated_tokens,
    finish_reason, raw_model_response, source_fingerprint, source_scale,
    mean_global_dataset, decoder_name, decoder_revision,
    decoder_compatibility_status, response_validation_status,
    numeric_reconstruction_status, is_complete, metadata
ON cellgemma.analysis_runs
FOR EACH ROW
EXECUTE FUNCTION cellgemma.invalidate_after_run_metadata_change();

CREATE OR REPLACE FUNCTION cellgemma.prevent_complete_after_token_limit()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.finish_reason = 'length' THEN
        NEW.is_complete := FALSE;
        NEW.response_validation_status := 'incomplete';
        NEW.result_fingerprint := NULL;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_prevent_complete_after_token_limit ON cellgemma.analysis_runs;
CREATE TRIGGER trg_prevent_complete_after_token_limit
BEFORE INSERT OR UPDATE OF finish_reason, is_complete, response_validation_status, result_fingerprint
ON cellgemma.analysis_runs
FOR EACH ROW
EXECUTE FUNCTION cellgemma.prevent_complete_after_token_limit();

CREATE OR REPLACE FUNCTION cellgemma.invalidate_runs_for_dataset_change()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    affected_dataset_id BIGINT;
    affected_run RECORD;
BEGIN
    IF TG_OP = 'DELETE' THEN
        affected_dataset_id := OLD.dataset_id;
    ELSE
        affected_dataset_id := NEW.dataset_id;
    END IF;

    FOR affected_run IN
        SELECT r.run_id
        FROM cellgemma.analysis_runs r
        JOIN cellgemma.batch_conditions c USING (condition_id)
        JOIN cellgemma.analysis_batches b USING (batch_id)
        WHERE b.dataset_id = affected_dataset_id
    LOOP
        PERFORM cellgemma.mark_run_for_revalidation(
            affected_run.run_id,
            TG_TABLE_NAME || '_changed_after_validation'
        );
    END LOOP;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION cellgemma.invalidate_runs_for_batch_change()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    affected_batch_id BIGINT;
    affected_run RECORD;
BEGIN
    IF TG_OP = 'DELETE' THEN
        affected_batch_id := OLD.batch_id;
    ELSE
        affected_batch_id := NEW.batch_id;
    END IF;

    FOR affected_run IN
        SELECT r.run_id
        FROM cellgemma.analysis_runs r
        JOIN cellgemma.batch_conditions c USING (condition_id)
        WHERE c.batch_id = affected_batch_id
    LOOP
        PERFORM cellgemma.mark_run_for_revalidation(
            affected_run.run_id,
            'analysis_batch_scientific_parameters_changed_after_validation'
        );
    END LOOP;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION cellgemma.invalidate_runs_for_condition_change()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    affected_condition_id BIGINT;
    affected_run RECORD;
BEGIN
    IF TG_OP = 'DELETE' THEN
        affected_condition_id := OLD.condition_id;
    ELSE
        affected_condition_id := NEW.condition_id;
    END IF;

    FOR affected_run IN
        SELECT run_id
        FROM cellgemma.analysis_runs
        WHERE condition_id = affected_condition_id
    LOOP
        PERFORM cellgemma.mark_run_for_revalidation(
            affected_run.run_id,
            'batch_condition_changed_after_validation'
        );
    END LOOP;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_invalidate_dataset_metadata ON cellgemma.datasets;
CREATE TRIGGER trg_invalidate_dataset_metadata
AFTER UPDATE OF
    source_type, file_sha256, organism, tissue, cell_type, assay, platform,
    pipeline_name, pipeline_version, normalization_method,
    gene_identifier_namespace, control_reference, method_description,
    processing_description, control_sample_available, control_sample_description,
    metadata
ON cellgemma.datasets
FOR EACH ROW
WHEN (
    ROW(
        OLD.source_type, OLD.file_sha256, OLD.organism, OLD.tissue, OLD.cell_type,
        OLD.assay, OLD.platform, OLD.pipeline_name, OLD.pipeline_version,
        OLD.normalization_method, OLD.gene_identifier_namespace, OLD.control_reference,
        OLD.method_description, OLD.processing_description, OLD.control_sample_available,
        OLD.control_sample_description, OLD.metadata
    ) IS DISTINCT FROM ROW(
        NEW.source_type, NEW.file_sha256, NEW.organism, NEW.tissue, NEW.cell_type,
        NEW.assay, NEW.platform, NEW.pipeline_name, NEW.pipeline_version,
        NEW.normalization_method, NEW.gene_identifier_namespace, NEW.control_reference,
        NEW.method_description, NEW.processing_description, NEW.control_sample_available,
        NEW.control_sample_description, NEW.metadata
    )
)
EXECUTE FUNCTION cellgemma.invalidate_runs_for_dataset_change();

DROP TRIGGER IF EXISTS trg_invalidate_dataset_assets ON cellgemma.dataset_assets;
CREATE TRIGGER trg_invalidate_dataset_assets
AFTER INSERT OR UPDATE OR DELETE ON cellgemma.dataset_assets
FOR EACH ROW
EXECUTE FUNCTION cellgemma.invalidate_runs_for_dataset_change();

DROP TRIGGER IF EXISTS trg_invalidate_dataset_cell_types ON cellgemma.dataset_cell_types;
CREATE TRIGGER trg_invalidate_dataset_cell_types
AFTER INSERT OR UPDATE OR DELETE ON cellgemma.dataset_cell_types
FOR EACH ROW
EXECUTE FUNCTION cellgemma.invalidate_runs_for_dataset_change();

DROP TRIGGER IF EXISTS trg_invalidate_dataset_qc_checks ON cellgemma.dataset_qc_checks;
CREATE TRIGGER trg_invalidate_dataset_qc_checks
AFTER INSERT OR UPDATE OR DELETE ON cellgemma.dataset_qc_checks
FOR EACH ROW
EXECUTE FUNCTION cellgemma.invalidate_runs_for_dataset_change();

DROP TRIGGER IF EXISTS trg_invalidate_batch_conditions ON cellgemma.batch_conditions;
CREATE TRIGGER trg_invalidate_batch_conditions
AFTER UPDATE OR DELETE ON cellgemma.batch_conditions
FOR EACH ROW
EXECUTE FUNCTION cellgemma.invalidate_runs_for_condition_change();

DROP TRIGGER IF EXISTS trg_invalidate_batch_scientific_parameters ON cellgemma.analysis_batches;
CREATE TRIGGER trg_invalidate_batch_scientific_parameters
AFTER UPDATE OF
    dataset_id, model_name, model_revision, prompt_template_id,
    mean_global_dataset, decoder_name, decoder_revision,
    decoder_compatibility_status, shared_parameters
ON cellgemma.analysis_batches
FOR EACH ROW
WHEN (
    ROW(
        OLD.dataset_id, OLD.model_name, OLD.model_revision, OLD.prompt_template_id,
        OLD.mean_global_dataset, OLD.decoder_name, OLD.decoder_revision,
        OLD.decoder_compatibility_status, OLD.shared_parameters
    ) IS DISTINCT FROM ROW(
        NEW.dataset_id, NEW.model_name, NEW.model_revision, NEW.prompt_template_id,
        NEW.mean_global_dataset, NEW.decoder_name, NEW.decoder_revision,
        NEW.decoder_compatibility_status, NEW.shared_parameters
    )
)
EXECUTE FUNCTION cellgemma.invalidate_runs_for_batch_change();

COMMENT ON COLUMN cellgemma.analysis_runs.result_fingerprint IS
    'SHA-256 over the exact run inputs, metadata, parsed gene list and decoder vector. Export requires recomputation against current DB rows.';

