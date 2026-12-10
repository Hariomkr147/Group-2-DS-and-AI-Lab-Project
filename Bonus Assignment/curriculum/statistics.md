# Mean, median and outliers
The arithmetic mean adds the observations and divides by their count. The median is the middle of the sorted data, with the two middle values averaged for an even sample size. A very high observation can pull the mean upwards while leaving the median fixed. For 20, 22, 24, 26 and 28 the mean and median are both 24. Replacing 28 with 128 raises the sum from 120 to 220. The mean rises to 44 while the median remains 24.

# Variance and spread
Variance measures squared distances from the mean. For a population, divide the sum by its size. The usual unbiased sample variance divides by n − 1 when estimating the population variance from independent draws with a common mean and finite variance. The estimated sample mean consumes one degree of freedom because the deviations add to zero. Standard deviation takes the square root and has the original data's units. Adding the same constant to each value leaves variance unchanged. Multiplying each by 3 multiplies variance by 9 and standard deviation by 3.

# Conditional probability
For P(B) greater than zero, P(A given B) equals P(A and B) divided by P(B). The denominator restricts attention to outcomes in B. For example, if P(A and B) = 0.20 and P(B) = 0.40, then P(A given B) = 0.50. Switching A and B changes the reference group. P(B given A) uses P(A) as its denominator and can differ from P(A given B).

# Frequency tables and charts
Counts show how many observations belong to each category. A relative frequency divides that count by the total number of observations. A bar chart represents categories. A histogram groups a quantitative variable into adjacent intervals. With unequal interval widths, make each bar's area proportional to the frequency. Its height is frequency divided by interval width when the vertical scale is frequency density.

# Quartiles and the interquartile range
Quartiles describe positions in ordered observations. Q1 and Q3 are approximately the 25th and 75th percentiles. IQR is Q3 minus Q1 and measures the spread of the middle half. One common box-plot rule flags values below Q1 − 1.5 IQR or above Q3 + 1.5 IQR for inspection. A flagged observation may be valid. Quantile calculation methods can differ on small samples, so state the convention when reproducing exact results.

# Independence and disjoint events
Events A and B are independent if P(A and B) = P(A) × P(B). With P(B) positive, this is equivalent to P(A given B) = P(A). Disjoint events have no shared outcomes. If both have positive probability and are disjoint, their intersection has probability zero while the product is positive, so they are dependent.

# Bayes' rule
Bayes' rule reverses the conditioning direction. P(A given B) equals P(B given A) × P(A) divided by P(B). The denominator includes all paths to B. If 1% of items are defective, a test flags 90% of defective items and 5% of nondefective items, the probability of a flag is 0.01 × 0.90 + 0.99 × 0.05 = 0.0585. The fraction of flags that are actually defective is 0.009 / 0.0585, approximately 15.4%.

# Discrete random variables and expectation
A discrete random variable assigns a number to each outcome. Its probability mass function gives the probabilities of its distinct values and sums to one. Expected value is the sum of each value multiplied by its probability. It describes a long-run average. An expected value can be 2.5 even if 2.5 is not a possible observed value. For a count of successes, write the count as a sum of indicator variables. Expected counts add even if the indicators are dependent.

# Binomial counts
The binomial model counts successes in a fixed number n of independent trials with a common success probability p. The probability of exactly k successes is choose(n,k) times p to the power k times (1−p) to the power n−k. A binomial count has mean np and variance np(1−p). Drawing a substantial share of a small population without replacement generally changes the success probability between draws.

# Association and correlation
The scatter plot can show direction, shape and outliers. Pearson correlation is a unit-free number from −1 to 1 that describes linear association. A symmetric curved relationship can have correlation near zero. An outlier can change the correlation substantially. A measured association alone does not establish causation because confounding or selection may explain it.
