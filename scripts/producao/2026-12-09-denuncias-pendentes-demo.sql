-- Denúncias pendentes para a demonstração da moderação (produção / Neon).
-- Cada uma segue as regras do app: quem denuncia e quem é denunciado participam da partida
-- citada, a data fica entre a criação da partida e hoje, e nada descreve algo "durante" uma
-- partida que ainda não aconteceu. O app não tem mensagem privada: onde a conversa foi fora
-- dele, a descrição diz "pelo WhatsApp". Juliana (report-2) e Thiago (report-3) já foram
-- advertidos, daí as reincidências. Idempotente: não duplica se rodar de novo.

BEGIN;

INSERT INTO reports (id, reported_user_id, reporter_user_id, match_id, reason, description,
                     created_at, status)
VALUES
    ('report-5', 'user-4', 'user-6', 'match-6', 'OTHER',
     'Mesmo depois da advertência, voltou a sair e entrar na partida várias vezes. Agora pede, '
     'pelo WhatsApp, que a gente segure vagas para amigos dela.',
     '2026-12-08 20:15:00', 'PENDING'),
    ('report-6', 'user-5', 'user-2', 'match-9', 'SPAM',
     'Depois da advertência por propaganda no chat, passou a mandar ofertas de uma loja de '
     'chuteiras para os participantes pelo WhatsApp.',
     '2026-12-07 14:40:00', 'PENDING'),
    ('report-7', 'user-3', 'user-4', 'match-9', 'FAKE_INFO',
     'O perfil diz que ele é de nível avançado, mas acho que exagerou para entrar nas partidas '
     'mais disputadas.',
     '2026-12-04 21:00:00', 'PENDING')
ON CONFLICT (id) DO NOTHING;

-- Conferência antes do COMMIT: denunciado e denunciante confirmados na partida citada.
SELECT r.id, r.status, r.reason, r.created_at,
       EXISTS (SELECT 1 FROM participants p WHERE p.match_id = r.match_id
               AND p.user_id = r.reported_user_id AND p.status = 'CONFIRMED') AS denunciado_ok,
       EXISTS (SELECT 1 FROM participants p WHERE p.match_id = r.match_id
               AND p.user_id = r.reporter_user_id AND p.status = 'CONFIRMED') AS denunciante_ok
FROM reports r WHERE r.id IN ('report-5', 'report-6', 'report-7') ORDER BY r.id;

COMMIT;
