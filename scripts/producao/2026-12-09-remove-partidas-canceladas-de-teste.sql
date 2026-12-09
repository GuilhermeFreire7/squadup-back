-- Remove as 3 partidas de teste com status CANCELLED (produção / Neon).
-- O app não tem rota de cancelamento: esse status foi gravado fora do app, e na demo aparecia
-- como um estado que ninguém consegue reproduzir. Nenhuma delas tem avaliação ou denúncia.
-- Só apaga se o id E o status baterem.

BEGIN;

CREATE TEMP TABLE alvo ON COMMIT DROP AS
SELECT id FROM matches
WHERE status = 'CANCELLED'
  AND id IN (
      'c47e7d78-f52d-44e1-a9aa-91d88b784aa2',  -- Basquete da Lagoa
      'd48101dd-23e6-4689-941e-cc26a4149a74',  -- Pelada na praia
      '70e1a0c8-40f8-4f17-b804-4b2d7c068301'   -- Pelada no Jardim Oceanico
  );

DELETE FROM messages WHERE match_id IN (SELECT id FROM alvo);
DELETE FROM participants WHERE match_id IN (SELECT id FROM alvo);
DELETE FROM matches WHERE id IN (SELECT id FROM alvo);

-- Conferência antes do COMMIT. Esperado: 0 partidas canceladas.
SELECT 'partidas canceladas' AS item, COUNT(*) AS valor FROM matches WHERE status = 'CANCELLED';

COMMIT;
