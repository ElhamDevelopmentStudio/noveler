import type {
  ApiResponse,
  ColabAccount,
  ColabAccountTestResponse,
  ColabOAuthExchangeDto,
  ColabOAuthStartResponse,
  ColabPoolSummary,
  CreateColabAccountDto,
  UpdateColabAccountDto,
} from "@novelova/shared-types";
import { apiClient } from "./api-client";

export async function getColabAccounts(): Promise<ColabAccount[]> {
  const response = await apiClient.get<ApiResponse<ColabAccount[]>>("/profile/colab/accounts");
  return response.data.data;
}

export async function getColabPoolSummary(): Promise<ColabPoolSummary> {
  const response = await apiClient.get<ApiResponse<ColabPoolSummary>>("/profile/colab/summary");
  return response.data.data;
}

export async function createColabAccount(payload: CreateColabAccountDto): Promise<ColabAccount> {
  const response = await apiClient.post<ApiResponse<ColabAccount>>(
    "/profile/colab/accounts",
    payload,
  );
  return response.data.data;
}

export async function updateColabAccount(
  accountId: string,
  payload: UpdateColabAccountDto,
): Promise<ColabAccount> {
  const response = await apiClient.put<ApiResponse<ColabAccount>>(
    `/profile/colab/accounts/${accountId}`,
    payload,
  );
  return response.data.data;
}

export async function deleteColabAccount(accountId: string): Promise<void> {
  await apiClient.delete<ApiResponse<null>>(`/profile/colab/accounts/${accountId}`);
}

export async function testColabAccount(accountId: string): Promise<ColabAccountTestResponse> {
  const response = await apiClient.post<ApiResponse<ColabAccountTestResponse>>(
    `/profile/colab/accounts/${accountId}/test`,
  );
  return response.data.data;
}

export async function testColabCredentials(
  credentialsJson: string,
  label = "colab",
): Promise<ColabAccountTestResponse> {
  const response = await apiClient.post<ApiResponse<ColabAccountTestResponse>>(
    "/profile/colab/test-credentials",
    { label, credentials_json: credentialsJson },
  );
  return response.data.data;
}

export async function startColabOAuth(): Promise<ColabOAuthStartResponse> {
  const response = await apiClient.get<ApiResponse<ColabOAuthStartResponse>>(
    "/profile/colab/oauth/start",
  );
  return response.data.data;
}

export async function exchangeColabOAuthCode(
  payload: ColabOAuthExchangeDto,
): Promise<ColabAccount> {
  const response = await apiClient.post<ApiResponse<ColabAccount>>(
    "/profile/colab/oauth/exchange",
    payload,
  );
  return response.data.data;
}
