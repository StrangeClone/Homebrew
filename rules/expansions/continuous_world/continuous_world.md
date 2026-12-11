# Continuous World

Dependencies: None

*Note: since this expansion relies on continuous random variables, it requires a computer sampling such variables, and cannot be played without an application tracking the game*

In this expansion, we substitute every dice throw with a uniformly sampled continuous variable between 1 and the max value of such dice. Ability scores and skills levels are continuous as well.

For the Ability scores, we use a Gaussian with average (12.2) and variance (8.1) equal to the ones of throwing 4 dices and discarding the worst result (it is advisable to use 0 as a min result). The ability bonus is defined as ```bonus = (value - 10) / 2```, without the integer approximation. To increase the value of an Ability, one can spend any amount of XP. Given a current ability score $l \in \mathbb{R}$ and an amount of XP to spend $x \in \mathbb{R}$, the final ability score $l_F \in \mathbb{R}$ is:

$$
l_F(l, x) = \sqrt{l^2 + l + \frac{2x}{L} + \frac{1}{4}} - \frac{1}{2}
$$

Being $L$ the number of XP required for each point of Ability score in the basic rules (200 XP by default, but Advancend Ability System may change it). Notice how if this formula is used to increase an integer score by the amount described in the basic rules, the final result is another integer. In other words, the system described in basic rules and the previous are equivalent.

Similarly, given the current level $s \in \mathbb{R}$ in a skill and an amount of XP to spend $x \in \mathbb{R}$, the final skill level $s_F \in \mathbb{R}$ is given by the same formula for the Ability scores, *mutatis mutandis*, where $L$ is equal to number of XP for each level in the basic rules (100 XP by default). This ensures the equivalence of this system with the one described in the basic rules.

*Compatibility Note*: while using the Advanced Health System, for a single body part $L$ becomes `20 * sum of part contributions`.