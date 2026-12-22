import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Outlet, useNavigate, useParams } from 'react-router-dom';
import { isTokenExpired } from '../../lib/utils';
import { io, Socket } from 'socket.io-client';
import type {
  AnswerResultPayload,
  Placements,
  PlayerGameOverPayload,
  PlayerJoinedPayload,
  PlayerPhase,
  PlayerResultsPayload,
  QuestionPayload,
  SyncStatePayload,
} from '../../types/game';

// ---------------------------------------------------------------------------
// Context
// ---------------------------------------------------------------------------

interface GameContextValue {
  phase: PlayerPhase;
  gameStatus: 'LOBBY' | 'IN_PROGRESS';
  roomCode: string;
  playerCount: number;
  hostDisconnected: boolean;
  currentQuestion: QuestionPayload | null;
  questionLocked: boolean;
  /** remainingSeconds from the last question_locked: 0 = time's up, > 0 = paused. */
  lockedRemainingSeconds: number | null;
  lastAnswerData: Record<string, unknown> | null;
  answerResult: AnswerResultPayload | null;
  questionResults: PlayerResultsPayload | null;
  gameOver: PlayerGameOverPayload | null;
  emitAnswer: (questionId: number, answerData: Record<string, unknown>, answerTimeMs: number) => void;
  /** image_labeling: sync the whole board as this player's draft (no reply). */
  emitPlacements: (questionId: number, placements: Placements) => void;
}

const GameContext = createContext<GameContextValue | null>(null);

export function useGame(): GameContextValue {
  const ctx = useContext(GameContext);
  if (!ctx) throw new Error('useGame must be used within GameLayout');
  return ctx;
}

// ---------------------------------------------------------------------------
// Layout
// ---------------------------------------------------------------------------

export default function GameLayout() {
  const { code = '' } = useParams<{ code: string }>();
  const navigate = useNavigate();
  // The socket effect below must run once per room. react-router 6's navigate changes identity
  // on every location change, so as a dependency it reconnected the socket on each page of the
  // game (a host reconnect locks the live question). Read it through a ref instead.
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const socketRef = useRef<Socket | null>(null);
  // Ref mirrors phase so socket event closures (registered once) can read current value.
  const phaseRef = useRef<PlayerPhase>('lobby');

  const [phase, setPhase] = useState<PlayerPhase>('lobby');
  const [gameStatus, setGameStatus] = useState<'LOBBY' | 'IN_PROGRESS'>('LOBBY');
  const [playerCount, setPlayerCount] = useState(0);
  const [hostDisconnected, setHostDisconnected] = useState(false);
  const [currentQuestion, setCurrentQuestion] = useState<QuestionPayload | null>(null);
  const [questionLocked, setQuestionLocked] = useState(false);
  const [lockedRemainingSeconds, setLockedRemainingSeconds] = useState<number | null>(null);
  const [lastAnswerData, setLastAnswerData] = useState<Record<string, unknown> | null>(null);
  const [answerResult, setAnswerResult] = useState<AnswerResultPayload | null>(null);
  const [questionResults, setQuestionResults] = useState<PlayerResultsPayload | null>(null);
  const [gameOver, setGameOver] = useState<PlayerGameOverPayload | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    const token = localStorage.getItem('token');
    if (!token || isTokenExpired(token)) {
      localStorage.removeItem('token');
      navigateRef.current(code ? `/name/${code}` : '/join', { replace: true });
      return;
    }
    if (!code) {
      navigateRef.current('/join', { replace: true });
      return;
    }

    const sock = io({
      path: '/socket.io',
      auth: (cb) => cb({ token: localStorage.getItem('token') ?? '' }),
      transports: ['websocket', 'polling'],
    });
    socketRef.current = sock;

    sock.on('connect', () => {
      setError('');
      if (phaseRef.current !== 'gameover') {
        sock.emit('join_room', { room_code: code, role: 'PLAYER' });
      }
    });

    sock.on('connect_error', (err) => {
      if (phaseRef.current !== 'gameover') {
        setError(`Connection error: ${err.message}`);
      }
    });

    sock.on('sync_state', (data: SyncStatePayload) => {
      setPlayerCount(data.playerCount ?? 0);
      if (data.questionLocked) setQuestionLocked(true);
      if (data.status === 'LOBBY') {
        setGameStatus('LOBBY');
        setPhase('lobby');
        navigateRef.current(`/game/${code}/lobby`, { replace: true });
      } else if (data.status === 'IN_PROGRESS') {
        // Game already running — update state but don't navigate; new_question
        // (or question_results) will drive routing to the correct page.
        setGameStatus('IN_PROGRESS');
      }
    });

    sock.on('player_joined', (data: PlayerJoinedPayload) => {
      setPlayerCount(data.playerCount);
    });

    sock.on('new_question', (data: QuestionPayload) => {
      setCurrentQuestion(data);
      setQuestionLocked(false);
      setLockedRemainingSeconds(null);
      // image_labeling: a late join carries the board this player had synced, so
      // the results can still mark it even if they never touch the board again.
      const draft = data.draftPlacements;
      setLastAnswerData(draft && Object.keys(draft).length > 0 ? { placements: draft } : null);
      setAnswerResult(null);
      setQuestionResults(null);
      setHostDisconnected(false);
      setPhase('question');
      navigateRef.current(`/game/${code}/question`);
    });

    sock.on('question_locked', (data: { remainingSeconds?: number }) => {
      setQuestionLocked(true);
      setLockedRemainingSeconds(typeof data?.remainingSeconds === 'number' ? data.remainingSeconds : null);
    });

    sock.on('question_unlocked', () => {
      setQuestionLocked(false);
    });

    sock.on('answer_received', (data: AnswerResultPayload) => {
      if (data.alreadyAnswered) return; // ignore duplicate-submit echo
      setAnswerResult(data);
      setPhase('feedback');
      navigateRef.current(`/game/${code}/feedback`);
    });

    sock.on('question_results', (data: PlayerResultsPayload) => {
      setQuestionResults(data);
      setPhase('results');
      navigateRef.current(`/game/${code}/results`);
    });

    sock.on('game_over', (data: PlayerGameOverPayload) => {
      phaseRef.current = 'gameover';
      setGameOver(data);
      setPhase('gameover');
      navigateRef.current(`/game/${code}/gameover`);
      sock.disconnect();
    });

    sock.on('host_disconnected', () => {
      setHostDisconnected(true);
    });

    sock.on('game_abandoned', () => {
      navigateRef.current('/join', { replace: true });
    });

    sock.on('error', (data: { message: string }) => {
      if (phaseRef.current !== 'gameover') {
        setError(data.message);
      }
    });

    return () => {
      sock.disconnect();
      socketRef.current = null;
    };
  }, [code]);

  function emitAnswer(questionId: number, answerData: Record<string, unknown>, answerTimeMs: number) {
    setLastAnswerData(answerData);
    socketRef.current?.emit('submit_answer', { question_id: questionId, answer_data: answerData, answer_time_ms: answerTimeMs });
  }

  function emitPlacements(questionId: number, placements: Placements) {
    setLastAnswerData({ placements });
    socketRef.current?.emit('update_placements', { question_id: questionId, placements });
  }

  if (error && phase !== 'gameover') {
    return (
      <div className="min-h-screen flex items-center justify-center p-4">
        <div className="text-center space-y-4">
          <p className="text-danger-text text-lg">{error}</p>
          <button className="min-h-11 px-3 text-accent-text underline" onClick={() => navigate('/join')}>
            Back to Join
          </button>
        </div>
      </div>
    );
  }

  return (
    <GameContext.Provider
      value={{ phase, gameStatus, roomCode: code, playerCount, hostDisconnected, currentQuestion, questionLocked, lockedRemainingSeconds, lastAnswerData, answerResult, questionResults, gameOver, emitAnswer, emitPlacements }}
    >
      {hostDisconnected && phase !== 'gameover' && (
        <div className="fixed top-0 inset-x-0 bg-warning text-on-warning text-center py-2 text-sm z-50">
          Host disconnected — waiting for them to reconnect…
        </div>
      )}
      <Outlet />
    </GameContext.Provider>
  );
}
