import asyncio
import asyncio
import time
import structlog
from quantbot.backtest.engine import BacktestEngine
from quantbot.backtest.analyzer import PerformanceAnalyzer
from quantbot.backtest.data_loader import HistoricalDataLoader

logger = structlog.get_logger(__name__)

async def run_backtest():
    logger.info("initializing_backtest_engine")
    
    data_loader = HistoricalDataLoader(testnet=False)
    analyzer = PerformanceAnalyzer()
    
    engine = BacktestEngine(data_loader, analyzer)
    
    # 30 day window ending now
    end_time = int(time.time() * 1000)
    start_time = end_time - (30 * 24 * 60 * 60 * 1000)
    
    metrics = engine.run_backtest("BTCUSDT", start_time, end_time)
    
    print("\n--- BACKTEST RESULTS ---")
    print(f"Total Return: {metrics.get('Total Return', 0.0) * 100:.2f}%")
    print(f"Sharpe Ratio (Ann): {metrics.get('Sharpe Ratio', 0.0):.2f}")
    print(f"Max Drawdown: {metrics.get('Max Drawdown', 0.0) * 100:.2f}%")
    print(f"Number of Trades: {metrics.get('Total Trades', 'N/A')}")
    print("------------------------\n")

if __name__ == "__main__":
    asyncio.run(run_backtest())
