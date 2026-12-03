import { apiClient } from "./api-client";
import type {
  ApiResponse,
  ArenaLeaderboardResponse,
  ArenaPacksAndModelsResponse,
  ArenaSession,
  ArenaSessionCreateDto,
  ArenaVoteCreateDto,
} from "@novelova/shared-types";

export async function getArenaPacksAndModels(): Promise<ArenaPacksAndModelsResponse> {
  const res = await apiClient.get<ApiResponse<ArenaPacksAndModelsResponse>>("/arena/packs");
  return res.data.data;
}

export async function listArenaSessions(limit = 20): Promise<ArenaSession[]> {
  const res = await apiClient.get<ApiResponse<ArenaSession[]>>("/arena/sessions", {
    params: { limit },
  });
  return res.data.data;
}

export async function createArenaSession(payload: ArenaSessionCreateDto): Promise<ArenaSession> {
  const res = await apiClient.post<ApiResponse<ArenaSession>>("/arena/sessions", payload);
  return res.data.data;
}

export async function getArenaSession(sessionId: string): Promise<ArenaSession> {
  const res = await apiClient.get<ApiResponse<ArenaSession>>(`/arena/sessions/${sessionId}`);
  return res.data.data;
}

export async function fetchArenaSampleArrayBuffer(
  sessionId: string,
  candidateId: string,
  lineId: string,
): Promise<ArrayBuffer> {
  const res = await apiClient.get<ArrayBuffer>(
    `/arena/sessions/${sessionId}/candidates/${candidateId}/audio/${lineId}`,
    { responseType: "arraybuffer" },
  );
  return res.data;
}

export async function castArenaVote(
  sessionId: string,
  payload: ArenaVoteCreateDto,
): Promise<ArenaSession> {
  const res = await apiClient.post<ApiResponse<ArenaSession>>(
    `/arena/sessions/${sessionId}/vote`,
    payload,
  );
  return res.data.data;
}

export async function revealArenaSession(sessionId: string): Promise<ArenaSession> {
  const res = await apiClient.post<ApiResponse<ArenaSession>>(`/arena/sessions/${sessionId}/reveal`);
  return res.data.data;
}

export async function getArenaLeaderboard(): Promise<ArenaLeaderboardResponse> {
  const res = await apiClient.get<ApiResponse<ArenaLeaderboardResponse>>("/arena/leaderboard");
  return res.data.data;
}
