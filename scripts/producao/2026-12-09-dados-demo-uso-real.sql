-- Dados da demo (produção / Neon): só estados que o app produziria em uso real.
-- Rodar inteiro no SQL Editor do Neon. Mexe só em linhas do seed, pelo id, numa transação.
-- Não altera status de denúncias nem dados criados pelo app (partidas e mensagens de teste).

BEGIN;

-- 1) Mensagem de criação: no app, `create_match` grava "Partida criada. Bem-vindos!" com o
--    ORGANIZADOR como remetente. O usuário "Sistema" do seed não existe no app real.
UPDATE messages SET sender_id = 'user-1', text = 'Partida criada. Bem-vindos!'
WHERE id = 'msg-1-1';
UPDATE messages SET sender_id = 'user-6', text = 'Partida criada. Bem-vindos!'
WHERE id = 'msg-3-1';

-- 2) Mensagens que a API nunca envia, ou com data relativa ("amanhã"), viram falas de pessoas.
UPDATE messages
SET text = 'Galera, quem for confirma presença pelo app pra gente fechar os times!'
WHERE id = 'msg-1-2';

UPDATE messages
SET sender_id = 'user-1',
    type = 'MESSAGE',
    text = 'Lembrando: domingo às 9h. Quem puder chega 10 min antes pra dividir os times! ⚽'
WHERE id = 'msg-1-7';

UPDATE messages
SET sender_id = 'user-6',
    type = 'MESSAGE',
    text = 'Fechou! Vagas completas, nos vemos na quadra. ✅'
WHERE id = 'msg-3-8';

-- 3) Toda partida do app nasce com a mensagem de criação. As do seed que não tinham ganham uma,
--    1 minuto antes da primeira mensagem do chat (se houver), sempre antes da partida.
INSERT INTO messages (id, match_id, sender_id, text, type, created_at)
SELECT replace(m.id, 'match-', 'msg-') || '-1',
       m.id,
       m.organizer_id,
       'Partida criada. Bem-vindos!',
       'SYSTEM',
       LEAST(
           COALESCE(
               (SELECT MIN(x.created_at) FROM messages x WHERE x.match_id = m.id)
                   - INTERVAL '1 minute',
               TIMESTAMP '2026-11-20 12:00:00'
           ),
           (m.date - 3) + TIME '12:00'
       )
FROM matches m
WHERE m.id IN ('match-2', 'match-4', 'match-5', 'match-6', 'match-7', 'match-8',
               'match-9', 'match-11', 'match-12', 'match-13')
  AND NOT EXISTS (
      SELECT 1 FROM messages s WHERE s.match_id = m.id AND s.type = 'SYSTEM'
  );

-- 4) Solicitação pendente só existe em partida que exige aprovação.
UPDATE matches SET requires_approval = TRUE WHERE id = 'match-2';

-- 5) O app não tem como cancelar partida: a match-10 (cancelada) sai.
DELETE FROM messages WHERE match_id = 'match-10';
DELETE FROM participants WHERE match_id = 'match-10';
DELETE FROM matches WHERE id = 'match-10';

-- 6) Denúncias que citavam partidas ainda não jogadas.
--    report-1: "discutindo durante a pelada" passa para a match-13 (encerrada, 31/05).
--    O denunciante vira o Thiago, porque o Guilherme deu nota 5 de comportamento ao Rafael.
UPDATE reports
SET reporter_user_id = 'user-5',
    match_id = 'match-13',
    created_at = '2026-05-31 15:00:00'
WHERE id = 'report-1';

--    report-2: a match-2 é em 22/12, então "não compareceu" não faz sentido.
UPDATE reports
SET reason = 'OTHER',
    description = 'Entra e sai da partida várias vezes, segurando a vaga de quem quer jogar.',
    created_at = '2026-12-05 09:30:00'
WHERE id = 'report-2';

--    report-4: violência na match-13 precisa ser depois das 09:00 de 31/05.
UPDATE reports SET created_at = '2026-05-31 11:30:00' WHERE id = 'report-4';

-- 7) Avaliações da match-13 (31/05): datas logo depois da partida.
UPDATE ratings SET created_at = '2026-05-31 14:00:00' WHERE id = 'rating-1';
UPDATE ratings SET created_at = '2026-05-31 15:30:00' WHERE id = 'rating-2';
UPDATE ratings SET created_at = '2026-05-31 16:00:00' WHERE id = 'rating-3';
UPDATE ratings SET created_at = '2026-06-01 09:00:00' WHERE id = 'rating-4';
UPDATE ratings SET created_at = '2026-05-31 14:30:00' WHERE id = 'rating-5';
UPDATE ratings SET created_at = '2026-06-01 10:00:00' WHERE id = 'rating-6';
UPDATE ratings SET created_at = '2026-06-01 11:00:00' WHERE id = 'rating-7';

-- 8) O usuário "Sistema" deixa de ser usado. Era uma conta com e-mail e senha do seed.
DELETE FROM refresh_tokens WHERE user_id = 'system';
DELETE FROM push_tokens WHERE user_id = 'system';
DELETE FROM users WHERE id = 'system';

-- Conferência antes do COMMIT. Esperado: 0 mensagens do 'system', 0 com "amanhã",
-- 1 mensagem de criação por partida do seed, 0 partidas match-10.
SELECT 'msgs do system' AS item, COUNT(*)::text AS valor FROM messages WHERE sender_id = 'system'
UNION ALL
SELECT 'msgs com amanhã', COUNT(*)::text FROM messages WHERE text ILIKE '%amanhã%'
UNION ALL
SELECT 'match-10', COUNT(*)::text FROM matches WHERE id = 'match-10'
UNION ALL
SELECT 'criação ' || m.id,
       (SELECT COUNT(*) FROM messages s WHERE s.match_id = m.id AND s.type = 'SYSTEM')::text
FROM matches m WHERE m.id LIKE 'match-%'
ORDER BY 1;

COMMIT;
