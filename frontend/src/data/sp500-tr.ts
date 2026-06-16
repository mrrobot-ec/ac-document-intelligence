import snapshot from "./sp500-tr.json";

/**
 * S&P 500 Total Return — monthly returns as decimal fractions, keyed "YYYY-MM".
 * This is a COMMITTED SNAPSHOT used as the benchmark on fund profiles.
 * It is not live market data and does not update; it ships with the app.
 */
export const sp500Tr: Record<string, number> = snapshot;
