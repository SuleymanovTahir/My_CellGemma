-- Model ranks are scoped to the direction-specific list.
-- The decoder starts rank numbering separately for UP and DOWN genes.

ALTER TABLE cellgemma.gene_results
    DROP CONSTRAINT IF EXISTS gene_results_run_id_model_rank_key;

ALTER TABLE cellgemma.gene_results
    ADD CONSTRAINT gene_results_run_sign_rank_key
    UNIQUE (run_id, model_sign, model_rank);

ALTER TABLE cellgemma.decoder_gene_values
    DROP CONSTRAINT IF EXISTS decoder_gene_values_run_id_model_rank_key;

ALTER TABLE cellgemma.decoder_gene_values
    ADD CONSTRAINT decoder_gene_values_run_sign_rank_key
    UNIQUE (run_id, model_sign, model_rank);

COMMENT ON COLUMN cellgemma.gene_results.model_rank IS
    'One-based position within the corresponding model_sign list, and + and - lists each start at 1.';

COMMENT ON COLUMN cellgemma.decoder_gene_values.model_rank IS
    'One-based position within the corresponding model_sign list, and + and - lists each start at 1. The decoder implementation may use zero-based offsets internally.';
