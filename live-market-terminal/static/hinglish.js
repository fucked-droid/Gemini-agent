/**
 * Hinglish Localization & Result Summary Engine for Live Indian Market Terminal.
 * Converts trading signals, analytics labels, and backend explanations into
 * natural, easy-to-understand Hinglish for Indian retail & pro traders.
 */
(function (root, factory) {
    if (typeof module === 'object' && module.exports) {
        module.exports = factory();
    } else {
        root.HinglishTranslator = factory();
    }
}(typeof self !== 'undefined' ? self : this, function () {
    const LABEL_MAP = {
        'STRONG BUY': 'STRONG BUY (Mazboot Tezi)',
        'BUY': 'BUY (Kharidari Mauka)',
        'WAIT FOR CONFIRMATION': 'CONFIRMATION KA INTEZAAR KAREIN',
        'WAIT': 'RUKO (CONFIRMATION PENDING)',
        'SELL': 'SELL (Bikwali Mauka)',
        'STRONG SELL': 'STRONG SELL (Mazboot Mandi)',
        'EXECUTION LOCKED': 'TRADE EXECUTION BAND HAI',
        'DATA UNAVAILABLE': 'DATA AVAILABLE NAHI HAI',
        'BULLISH': 'Bullish (Tezi)',
        'BEARISH': 'Bearish (Mandi)',
        'NEUTRAL': 'Neutral (Sideways)',
        'SIDEWAYS': 'Sideways (Range-Bound)',
        'CONSOLIDATION': 'Consolidation (Range mein)',
        'BULLISH EXPANSION': 'Bullish Expansion (Tezi ka Move)',
        'BEARISH EXPANSION': 'Bearish Expansion (Mandi ka Move)',
        'NEUTRAL CONSOLIDATION': 'Neutral Consolidation (Range mein)',
        'ABOVE VWAP': 'VWAP ke Upar (Tezi Sign)',
        'BELOW VWAP': 'VWAP ke Neeche (Kamzori Sign)',
        'AT VWAP': 'VWAP ke Paas (Equilibrium)',
        'BUYERS DOMINATING': 'Buyers Haavi Hain',
        'SELLERS DOMINATING': 'Sellers Haavi Hain',
        'BALANCED': 'Balanced (Barabar Takkar)',
        'BUYER DOMINANT': 'BUYERS HAAVI',
        'SELLER DOMINANT': 'SELLERS HAAVI',
        'UNAVAILABLE': 'Available Nahi',
        'NO DATA': 'DATA NAHI HAI',
        'LOW RISK': 'KAM RISK',
        'MODERATE RISK': 'MEDIUM RISK',
        'HIGH RISK': 'HIGH RISK (SAVDHAAN)',
        'CONFIRMED': 'CONFIRMED (Pakka Setup)',
        'CONFIRMATION PENDING': 'CONFIRMATION BAAKI HAI',
        'INVALID': 'INVALID / DATA NAHI',
        'NO CONFIRMED SETUP': 'ABHI KOI PAKKA SETUP NAHI',
        'BULLISH CONFIRMED': 'BULLISH SETUP PAKKA HAI',
        'BEARISH CONFIRMED': 'BEARISH SETUP PAKKA HAI',
        'NO DIVERGENCE': 'KOI DIVERGENCE NAHI',
        'BULLISH ABSORPTION': 'Bullish Absorption (Buyers Rok Rahe Hain)',
        'BEARISH ABSORPTION': 'Bearish Absorption (Sellers Rok Rahe Hain)',
        'BULLISH DIVERGENCE': 'Bullish Divergence (Upar Jane ka Signal)',
        'BEARISH DIVERGENCE': 'Bearish Divergence (Neeche Aane ka Signal)',
        'EXECUTION LOCKED — WAITING FOR CONFIRMATION': 'Execution Band Hai — Confirmation ka Intezaar Karein',
        'EXECUTION LOCKED (MARKET CLOSED)': 'Execution Band Hai (Market Band Hai)',
        '0% (100% CASH)': '0% Position (100% Cash Safe Rakhein)',
        'POSITIVE': 'Positive (Bullish)',
        'NEGATIVE': 'Negative (Bearish)',
        'UP': 'UPAR (TEZI)',
        'DOWN': 'NEECHE (MANDI)',
        'LIVE': 'LIVE',
        'HISTORICAL': 'HISTORICAL (Purana Data)',
        'DELAYED': 'DELAYED (Slow Feed)',
        'REALTIME': 'REALTIME',
        'STALE': 'STALE (Data Ruka Hua Hai)',
        'WELL CALIBRATED': 'ACHHE SE CALIBRATED',
        'AWAITING BACKTEST': 'BACKTEST DATA KA INTEZAAR',
    };

    const PHRASE_REPLACEMENTS = [
        [/Macro calendar clear\s*[•|-]?\s*No event lock/gi, 'Koi bada macro event nahi hai • Normal market flow'],
        [/No immediate opposing supply barrier detected\.?/gi, 'Upar koi turant bada supply resistance nahi dikh raha.'],
        [/Insufficient Data/gi, 'Abhi poora data available nahi hai'],
        [/Wait for confirmed session price action\.?/gi, 'Confirmed price action aur candle close ka intezaar karein.'],
        [/Analyzing 1H, 15M, and 5M intraday alignment\.{0,3}/gi, '1H, 15M aur 5M timeframes ka alignment check ho raha hai...'],
        [/Calibrating directional probabilities\.{0,3}/gi, 'Aane wale moves ki probability calculate ho rahi hai...'],
        [/Analyzing Order Blocks, FVGs, and Liquidity Sweeps\.{0,3}/gi, 'Order Blocks, FVG aur Liquidity Sweeps check kiye ja rahe hain...'],
        [/Evaluating opposing supply barriers and overhead liquidity\.{0,3}/gi, 'Upar ke resistance aur reversal risk ko check kiya ja raha hai...'],
        [/Synchronizing market internals\.{0,3}/gi, 'Market internals aur order flow sync ho raha hai...'],
        [/Evaluating flow\.{0,3}/gi, 'Institutional flow check ho raha hai...'],
        [/Tape Balanced/gi, 'Buyers aur Sellers barabar hain'],
        [/CVD:\s*Unavailable\s*\|\s*Zero Tick Feed/gi, 'CVD: Available nahi | Live tick feed nahi aa rahi'],
        [/Option chain feed unavailable \(Offline\)/gi, 'Option chain feed abhi offline hai'],
        [/Options feed unavailable/gi, 'Options data abhi available nahi hai'],
        [/Agrees w\/ 1H/gi, '1H ke saath match kar raha hai'],
        [/Diverges 1H/gi, '1H se alag direction mein hai'],
        [/Pullback in Uptrend/gi, 'Uptrend mein Pullback Mauka'],
        [/Bullish Order Block Retest/gi, 'Bullish Order Block par Retest'],
        [/Bearish Order Block Retest/gi, 'Bearish Order Block par Retest'],
        [/Bullish Fair Value Gap Retest/gi, 'Bullish FVG Gap par Retest'],
        [/Bearish Fair Value Gap Retest/gi, 'Bearish FVG Gap par Retest'],
        [/Liquidity Sweep Reversal/gi, 'Liquidity Sweep ke baad Reversal'],
        [/Capital Preservation Mode/gi, 'Capital Bachane ka Mode (Safe Rahein)'],
        [/STAND ASIDE — DO NOT SHORT/gi, 'DOOR RAHEIN — SHORT MAT KAREIN'],
        [/STAND ASIDE — DO NOT LONG/gi, 'DOOR RAHEIN — LONG MAT KAREIN'],
        [/No confirmed entry\.?/gi, 'Abhi koi pakka entry signal nahi hai.'],
        [/Wait for price confirmation/gi, 'Price confirmation ka intezaar karein'],
        [/higher timeframe/gi, 'bada timeframe'],
        [/intraday trend/gi, 'intraday trend'],
        [/breakout/gi, 'breakout'],
        [/breakdown/gi, 'breakdown'],
        [/support/gi, 'support'],
        [/resistance/gi, 'resistance'],
        [/bullish/gi, 'bullish (tezi)'],
        [/bearish/gi, 'bearish (mandi)'],
    ];

    function translateLabel(val) {
        if (val === null || val === undefined) return '';
        const str = String(val).trim();
        if (!str) return '';
        const upper = str.toUpperCase();
        if (LABEL_MAP[upper]) return LABEL_MAP[upper];
        return str;
    }

    function translateSentence(text) {
        if (!text) return '';
        let out = String(text);
        const upper = out.trim().toUpperCase();
        if (LABEL_MAP[upper]) return LABEL_MAP[upper];
        for (const [pattern, replacement] of PHRASE_REPLACEMENTS) {
            out = out.replace(pattern, replacement);
        }
        return out;
    }

    function buildDecisionQuote(classified, isMarketClosed) {
        if (isMarketClosed) {
            return 'NSE market abhi band hai. Live trade execution band hai, lekin chart aur analysis models chalu hain.';
        }
        if (classified.hasValidSetup) {
            const actionHin = translateLabel(classified.recommendation);
            return `Pakka setup mila hai: ${actionHin}. Sirf strict Stop-Loss aur sahi risk management ke saath hi manual trade lein.`;
        }
        return 'Abhi koi pakka structural setup nahi bana hai. Jaldi mein entry na lein, confirmation ka intezaar karein.';
    }

    function buildDecisionReasons({ isMarketClosed, symStat, symName, verifiedPrice, curr, classified }) {
        const reasons = [];
        if (isMarketClosed) {
            const sessionDate = symStat.trading_session_date || 'Pichhla session';
            const nextSession = symStat.next_trading_session_date
                ? `Agla trading session ${symStat.next_trading_session_date} ko subah 09:15 AM IST par khulega.`
                : 'Agla regular trading session agle trading din subah 09:15 AM IST par khulega.';
            reasons.push(`Market abhi band hai. ${sessionDate} ka official closing data verified hai. ${nextSession}`);
        } else {
            reasons.push('NSE ka live market session (09:15 - 15:30 IST) abhi chalu hai. Real-time price aur order flow track ho raha hai.');
        }

        if (verifiedPrice > 0) {
            const isLiveFeed = !isMarketClosed && symStat.data_mode === 'LIVE';
            const formattedPrice = Number(verifiedPrice).toLocaleString('en-IN', { minimumFractionDigits: 2 });
            reasons.push(`Data Check: ${symName} ka price ${curr}${formattedPrice} par verified hai (${isLiveFeed ? 'Live Real-Time Feed' : 'Verified Historical Session Data'}).`);
            reasons.push('Market structure, VWAP level aur saare technical indicators is session ke hisaab se updated hain.');
        } else {
            reasons.push('Market data feed abhi available nahi hai ya verify ho rahi hai.');
        }

        if (isMarketClosed) {
            reasons.push('Market band hone ki wajah se execution locked hai. System kabhi auto-trade nahi karta — har trade trader ke manual decision par hota hai.');
        } else if (!classified.hasValidSetup) {
            reasons.push('Abhi high-confidence setup nahi bana hai, isliye execution locked hai. Capital safe rakhna pehli priority hai.');
        } else {
            reasons.push(`Confirmed ${classified.recommendation} setup ke liye manual trade planning chalu hai. Koi auto-order nahi lagta, discipline se Stop-Loss follow karein.`);
        }
        return reasons;
    }

    function buildForecastSummary(forecasts) {
        if (!forecasts || !forecasts.horizons) {
            return 'Aane wale moves ki probability calculate ho rahi hai...';
        }
        const entries = Object.entries(forecasts.horizons);
        let upCount = 0;
        let downCount = 0;
        let totalProb = 0;
        for (const [, fData] of entries) {
            const dir = String(fData.direction || 'NEUTRAL').toUpperCase();
            if (dir === 'UP') upCount += 1;
            else if (dir === 'DOWN') downCount += 1;
            if (fData.probability_up != null) totalProb += Number(fData.probability_up) * 100;
        }
        const avgProb = entries.length ? (totalProb / entries.length).toFixed(0) : '50';
        if (upCount >= 3) {
            return `Result Samajh: Zyadatar timeframes (${upCount}/${entries.length}) upar jane ka ishara de rahe hain (Avg UP chance: ${avgProb}%). Pullback par buying dekh sakte hain.`;
        }
        if (downCount >= 3) {
            return `Result Samajh: Zyadatar timeframes (${downCount}/${entries.length}) neeche aane ka ishara de rahe hain (Avg UP chance: ${avgProb}%). Upar se selling pressure aa sakta hai.`;
        }
        return `Result Samajh: Short-term forecasts mixed hain (${upCount} UP, ${downCount} DOWN, Avg UP chance: ${avgProb}%). Market sideways ya volatile reh sakta hai, confirmation ka wait karein.`;
    }

    function buildMtfSummary(bias, rawExplanation) {
        const dir = String((bias && bias.overall_direction) || '').toUpperCase();
        const align = (bias && bias.timeframe_alignment) || '';
        if (dir.includes('BULLISH')) {
            return `Result Samajh: Overall trend Bullish hai (${align || 'Timeframes aligned'}). Buyers active hain — resistance todne ya support retest par long setup banta hai.`;
        }
        if (dir.includes('BEARISH')) {
            return `Result Samajh: Overall trend Bearish hai (${align || 'Timeframes aligned'}). Sellers haavi hain — bounce par weakness ya breakdown par short setup dekhein.`;
        }
        if (rawExplanation) {
            return `Result Samajh: ${translateSentence(rawExplanation)}`;
        }
        return 'Result Samajh: 1H, 15M aur 5M timeframes abhi ek direction mein nahi hain. Jab tak teeno align na hon, wait karna safe rahega.';
    }

    return {
        translateLabel,
        translateSentence,
        buildDecisionQuote,
        buildDecisionReasons,
        buildForecastSummary,
        buildMtfSummary,
    };
}));
