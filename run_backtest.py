import asyncio
import structlog
from quantbot.backtest.engine import BacktestEngine
from quantbot.backtest.analyzer import PerformanceAnalyzer
from quantbot.backtest.data_loader import HistoricalDataLoader

logger = structlog.get_logger(__name__)

async def run_backtest():
    logger.info("initializing_backtest_engine")
    
    data_loader = HistoricalDataLoader("data/mock", testnet=False)  # live klines, public endpoint
    analyzer = PerformanceAnalyzer()
    
    engine = BacktestEngine(data_loader, analyzer)
    
    start_time = 1600000000000
    end_time = 1600086400000
    
    metrics = engine.run_backtest("BTCUSDT", start_time, end_time)
    
    print("\n--- BACKTEST RESULTS ---")
    print(f"Total Return: {metrics.get('Total Return', 0.0) * 100:.2f}%")
    print(f"Sharpe Ratio (Ann): {metrics.get('Sharpe Ratio', 0.0):.2f}")
    print(f"Max Drawdown: {metrics.get('Max Drawdown', 0.0) * 100:.2f}%")
    print("------------------------\n")

if __name__ == "__main__":
    asyncio.run(run_backtest())
