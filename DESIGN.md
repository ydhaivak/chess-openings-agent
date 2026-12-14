**User Story**

As a beginner chess player, I want an agentic coach that is able to understand different chess moves and strategies so that I can learn and practice chess openings with different scenarios, and understand why the moves are played.

People new to chess will soon realize that it’s very important to learn and hone in chess openings, for both white and black, so that you’re setting yourself for success during the middle and end game. Since there are so many ways a chess opening can evolve, which depends on how the opponent chooses to open, it’s often difficult to practice these scenarios because there are just too many ways it could pan out. 

The goal of this agent is to help users understand why a certain move was good or bad, and whether it contributes to the goal of the opening. However, since LLMs are inherently bad at  chess, and tend to hallucinate a lot especially with moves and strategies, I need a way to base the strategies and facts on code, rather than LLMs words, and just use the LLMs for explaining or elaborating on the moves. 

**Design** 

The main design rule, as mentioned earlier, is that the facts would have to come from code, and the words would come from the LLM. 

![Opening Coach pipeline](docs/pipeline.png)

On each turn, the following happens over 4 steps via /analyze:

1\. Facts (gather\_facts()): With python-chess I determine if the move is valid, and with Stockfish I get an evaluation of the position before and after the move, plus some candidate moves. From the Lichess cache I can also tell what opening we're in, and various statistics about the move. The move can then be labeled as "on plan", sideline, blunder, etc.

2\. Coach (coach\_draft()): These facts plus some context-specific instructions (based on current opening, color, game mode, square) go to Gemini. 

3\. Guardrails (check\_guardrails()): There's always a risk that Gemini will suggest invalid moves, so all of the coach's suggestions are validated for legality in the relevant position. Invalid moves are reported back to the coach (up to 2 times).

4\. Critic: I have a separate LLM act as a critic to the generator. So the critic receives the same facts as step 1, plus the coach's answer, and verifies that the explanation makes sense in light of the stockfish evals, that no obvious threats are missed, that blunders aren't commended, etc.   
Data read and written:   
\- Various info from the Lichess cache; Stockfish evals; responses from Gemini (via Vertex AI).  
\- All requests and their results (number of retries, violations found, critic outcome, tokens used, time taken) to logs/analyze.jsonl. Summary info available via /stats.  
\- Shows notes, badges and arrows to the user.

As the Lichess API needs authentication and can be finicky with non-browser users, I ran a script once to pre-populate about 1,600 positions. 

**Evaluation** 

The primary purpose of running an evaluation here is simply to check that the output makes sense, i.e. agrees with Stockfish and other databases. I was also interested in knowing if this would be beneficial to the target audience, that is, beginners to low-intermediate.

So I created an "offline" evaluation suite, consisting of 15 different positions. These covered various phases of the game and a range of moves, from very good ones, to off-the-beat-path, to incorrect move order, to typical blunders a new chess players may fall into. I knew what response I expected from the coach in each case, so I wrote some code to verify that the appropriate badge and opening was returned, and that any suggested moves were valid, and so on. Also, where an error was suggested by the coach, I expected it to point out the follow-up for Black.

I also added a number of obvious "errors" such as invalid moves, invalid opening names and so on, just to test that the various safety mechanisms would pick them up. All were picked up by the guardrails and all 3 runs had all errors flagged by the critic.

**Token Cost** 

One "task" corresponds to one call to /analyze. As mentioned above, I typically play 15 moves, although there's nothing stopping me continuing until checkmate. So I'd expect about 2 calls (coach then critic) per move, more if there are retries. A move would therefore typically use around 1000 tokens, maybe 3000 with several retries. With current pricing of 0.30 USD per 1M tokens (Gemini 3.5 Flash-Lite), that's \$0.0003 per move, or around 0.5c per 15-move game. Note that I don't pay any tokens for the Stockfish calls (for opening database search, or as my playing partner).

**Metrics**

If I were expanding this, I think I'd be more interested in various quality rates, particularly the rate at which guardrails and the critic flag responses, and the rate at which we fall back to another method. All of these are available via /stats. I'd also try to reduce the time to initial load, and tokens used per move. It would be interesting to know the rate at which users continue to return to use the app.

**Risks**

The main risk was whether or not the model is able to give an adequate explanation of basic theory and so on to a beginner to intermediate player. Given all the information will be verified against "ground truth", I thought there would be a reasonable chance, although I was a little worried about LLM knowledge of chess.

What happened first was guardrails caught problems on 74% of the notes and 37% fell back to the safe templates. For example, the coach kept suggesting Be3, which is an illegal move. It also mixes up what you should have played with what to play next. However, once I gave the coach a candidate list using Stockfish’s top moves and book moves, and made it pick only from that list, the results improved significantly. 
