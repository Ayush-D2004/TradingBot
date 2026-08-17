#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include <pybind11/numpy.h>
#include "../include/order_book.hpp"
#include "../include/feature_engine.hpp"
#include "../include/backtest_engine.hpp"

namespace py = pybind11;

PYBIND11_MODULE(_ccore, m) {
    m.doc() = "QuantBot C++ Core Extension";

    py::class_<quantbot::OrderBook>(m, "OrderBook")
        .def(py::init<>())
        .def("apply_snapshot", &quantbot::OrderBook::apply_snapshot)
        .def("apply_delta", &quantbot::OrderBook::apply_delta)
        .def("get_bid", &quantbot::OrderBook::get_bid, py::arg("level") = 0)
        .def("get_ask", &quantbot::OrderBook::get_ask, py::arg("level") = 0)
        .def("get_bid_size", &quantbot::OrderBook::get_bid_size, py::arg("level") = 0)
        .def("get_ask_size", &quantbot::OrderBook::get_ask_size, py::arg("level") = 0)
        .def("get_midprice", &quantbot::OrderBook::get_midprice)
        .def("get_microprice", &quantbot::OrderBook::get_microprice, py::arg("levels") = 5)
        .def("get_queue_imbalance", &quantbot::OrderBook::get_queue_imbalance, py::arg("levels") = 5)
        .def("get_spread_bps", &quantbot::OrderBook::get_spread_bps)
        .def("get_last_update_ns", &quantbot::OrderBook::get_last_update_ns)
        .def("is_valid", &quantbot::OrderBook::is_valid);

    py::class_<quantbot::FeatureSnapshot>(m, "FeatureSnapshot")
        .def_readwrite("rv_1h", &quantbot::FeatureSnapshot::rv_1h)
        .def_readwrite("rv_4h", &quantbot::FeatureSnapshot::rv_4h)
        .def_readwrite("vol_ratio", &quantbot::FeatureSnapshot::vol_ratio)
        .def_readwrite("ofi_1m", &quantbot::FeatureSnapshot::ofi_1m)
        .def_readwrite("ofi_5m", &quantbot::FeatureSnapshot::ofi_5m)
        .def_readwrite("queue_imbalance", &quantbot::FeatureSnapshot::queue_imbalance)
        .def_readwrite("microprice", &quantbot::FeatureSnapshot::microprice)
        .def_readwrite("midprice", &quantbot::FeatureSnapshot::midprice)
        .def_readwrite("spread_bps", &quantbot::FeatureSnapshot::spread_bps)
        .def_readwrite("vpin", &quantbot::FeatureSnapshot::vpin)
        .def_readwrite("hurst", &quantbot::FeatureSnapshot::hurst)
        .def_readwrite("adx_14", &quantbot::FeatureSnapshot::adx_14)
        .def_readwrite("mom_z_1h", &quantbot::FeatureSnapshot::mom_z_1h)
        .def_readwrite("mom_z_4h", &quantbot::FeatureSnapshot::mom_z_4h)
        .def_readwrite("mom_z_24h", &quantbot::FeatureSnapshot::mom_z_24h)
        .def_readwrite("funding_rate", &quantbot::FeatureSnapshot::funding_rate)
        .def_readwrite("funding_z", &quantbot::FeatureSnapshot::funding_z)
        .def_readwrite("liquidation_rate_5m", &quantbot::FeatureSnapshot::liquidation_rate_5m)
        .def_readwrite("spread_percentile", &quantbot::FeatureSnapshot::spread_percentile);

    py::class_<quantbot::FeatureEngine>(m, "FeatureEngine")
        .def(py::init<size_t>(), py::arg("capacity") = 100000)
        .def("push_trade", &quantbot::FeatureEngine::push_trade)
        .def("push_quote", &quantbot::FeatureEngine::push_quote)
        .def("compute_ofi", &quantbot::FeatureEngine::compute_ofi)
        .def("compute_vpin", &quantbot::FeatureEngine::compute_vpin)
        .def("compute_all", [](quantbot::FeatureEngine& self,
                               uint64_t as_of_ns,
                               py::array_t<double> closes_1m,
                               py::array_t<double> high_1m,
                               py::array_t<double> low_1m,
                               double queue_imbalance,
                               double microprice,
                               double midprice,
                               double spread_bps,
                               double funding_rate,
                               double funding_z,
                               double liquidation_rate_5m,
                               double spread_percentile) {
            py::buffer_info c_info = closes_1m.request();
            py::buffer_info h_info = high_1m.request();
            py::buffer_info l_info = low_1m.request();
            
            return self.compute_all(
                as_of_ns,
                static_cast<const double*>(c_info.ptr), c_info.size,
                static_cast<const double*>(h_info.ptr),
                static_cast<const double*>(l_info.ptr),
                queue_imbalance, microprice, midprice, spread_bps, funding_rate,
                funding_z, liquidation_rate_5m, spread_percentile
            );
        });

    py::class_<quantbot::BacktestTrade>(m, "BacktestTrade")
        .def_readwrite("open_time", &quantbot::BacktestTrade::open_time)
        .def_readwrite("close_time", &quantbot::BacktestTrade::close_time)
        .def_readwrite("entry_price", &quantbot::BacktestTrade::entry_price)
        .def_readwrite("exit_price", &quantbot::BacktestTrade::exit_price)
        .def_readwrite("side", &quantbot::BacktestTrade::side)
        .def_readwrite("pnl", &quantbot::BacktestTrade::pnl)
        .def_readwrite("fees", &quantbot::BacktestTrade::fees);

    py::class_<quantbot::BacktestResult>(m, "BacktestResult")
        .def_readwrite("equity_curve", &quantbot::BacktestResult::equity_curve)
        .def_readwrite("trades", &quantbot::BacktestResult::trades)
        .def_readwrite("total_fees", &quantbot::BacktestResult::total_fees)
        .def_readwrite("total_slippage", &quantbot::BacktestResult::total_slippage);

    py::class_<quantbot::BacktestLoop>(m, "BacktestLoop")
        .def(py::init<>())
        .def("run", [](quantbot::BacktestLoop& self,
                       py::array_t<double> open,
                       py::array_t<double> high,
                       py::array_t<double> low,
                       py::array_t<double> close,
                       py::array_t<double> volume,
                       py::array_t<uint64_t> timestamps,
                       py::array_t<double> signals,
                       double initial_capital,
                       double maker_fee,
                       double taker_fee,
                       double slippage_bps) {
            
            py::buffer_info o_buf = open.request();
            py::buffer_info h_buf = high.request();
            py::buffer_info l_buf = low.request();
            py::buffer_info c_buf = close.request();
            py::buffer_info v_buf = volume.request();
            py::buffer_info t_buf = timestamps.request();
            py::buffer_info s_buf = signals.request();

            size_t n_bars = o_buf.size;

            return self.run(
                static_cast<const double*>(o_buf.ptr),
                static_cast<const double*>(h_buf.ptr),
                static_cast<const double*>(l_buf.ptr),
                static_cast<const double*>(c_buf.ptr),
                static_cast<const double*>(v_buf.ptr),
                static_cast<const uint64_t*>(t_buf.ptr),
                static_cast<const double*>(s_buf.ptr),
                n_bars,
                initial_capital, maker_fee, taker_fee, slippage_bps
            );
        });
}
